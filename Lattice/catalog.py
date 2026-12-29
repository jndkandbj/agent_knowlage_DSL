"""Typed model profiles and application-wide retrieval settings."""
import os
import re
import time
import engine
import model_services
import model_discovery
from knowledge import _Embedder
from storage import secret, uid

LOCAL = {"id": "local", "name": "本地摘录", "provider": "local", "model": "原文检索", "type": "chat"}
TYPES = ("chat", "embedding", "rerank", "vllm", "asr")


def field(d, k, n=100, optional=False):
    v = d.get(k, "")
    if not isinstance(v, str) or "\0" in v or len(v) > n or (not optional and not v.strip()):
        raise ValueError(f"请检查 {k} 字段（上限 {n} 字符）")
    return v.strip()


def credentials(item):
    env_name = item.get("api_key_env", "")
    if env_name:
        return dict(item, api_key=os.environ.get(env_name, ""))
    return dict(item, api_key=secret(item.get("key", ""), True))


def friendly_error(exc):
    text=str(exc); low=text.lower()
    for code,msg in (("401","密钥无效或已过期（401），请检查 API Key"),("403","无权限访问该模型（403），请确认账号开通情况"),
                     ("404","模型或地址不存在（404），请检查模型 ID 与服务地址"),("429","请求太频繁或额度不足（429），稍后再试或检查余额")):
        if code in text: return msg
    if "timed out" in low or "timeout" in low: return "连接超时，请检查网络或服务地址后重试"
    if "name or service not known" in low or "getaddrinfo" in low or "nodename" in low: return "域名解析失败（DNS），请检查服务地址"
    if "ssl" in low or "certificate" in low or "tls" in low: return "TLS/证书校验失败，请检查服务地址是否为正确的 HTTPS"
    return text


class Catalog:
    def __init__(self, db, kb):
        self.db, self.kb = db, kb
        self.error = ""

    def restore(self):
        db, kb = self.db, self.kb
        saved = db.get("meta", "embedding", True)
        if saved.get("model"):
            # A stable ID makes this safe to resume if interrupted between writes.
            old_id = "legacy-embedding"
            if not db.get("model", old_id, True):
                db.put("model", dict(id=old_id, name=self._free_name(), type="embedding",
                                     url=saved["url"], model=saved["model"], key=saved.get("key", ""),
                                     provider="openai", revision=uid()))
            saved = db.put("meta", dict(id="embedding", model_id=old_id))
        try:
            config = {} if saved else None
            if saved.get("model_id"):
                config = credentials(self.get(saved["model_id"], "embedding"))
            kb.set_embedder(_Embedder(config))
        except (ValueError, OSError) as exc:
            self.error = str(exc)

    def _free_name(self):
        names = {m["name"] for m in self.db.all("model")}
        candidate = "知识库向量"
        i = 1
        while candidate in names:
            i += 1
            candidate = f"知识库向量 {i}"
        return candidate

    def get(self, ident, kind):
        item = LOCAL if ident == "local" else self.db.get("model", ident)
        if item.get("type", "chat") != kind:
            raise ValueError("模型类别与用途不匹配，请重新选择")
        return item

    def active(self, kind):
        return self.db.get("meta", kind, True).get("model_id", "")

    def state(self):
        models = [LOCAL]
        for item in self.db.all("model"):
            item.setdefault("type", "chat")
            saved_key=bool(item.pop("key", ""))
            env_name=item.get("api_key_env","")
            item["has_key"] = saved_key or bool(env_name and os.environ.get(env_name))
            item["key_source"] = ("env:"+env_name) if env_name else ("saved" if saved_key else "none")
            models.append(item)
        saved = self.db.get("meta", "embedding", True)
        ident = saved.get("model_id", "")
        selected = next((m for m in models if m["id"] == ident), {})
        emb = self.kb._embedder
        info = dict(id=ident, url=selected.get("url", ""), model=selected.get("model", emb.model),
                    has_key=selected.get("has_key", False), env=not saved and bool(emb.identity),
                    error=self.error)
        defaults=dict(chat=self.db.get("meta","default_chat",True).get("model_id",""),
                      embedding=ident, rerank=self.active("rerank"))
        usage=self.usage_7d()
        for m in models:
            m["is_default"]=defaults.get(m.get("type","chat"))==m["id"]
            m["usage_7d"]=usage.get(m["id"],{"calls":0,"tokens":0})
        return dict(models=models, embeddings=bool(emb.identity), embedding=info,
                    reranker=self.active("rerank"), defaults=defaults)

    def _draft(self, d):
        old = self.db.get("model", d["id"]) if d.get("id") else {}
        kind = d.get("type", old.get("type", "chat"))
        if kind not in TYPES or (old and kind != old.get("type", "chat")):
            raise ValueError("模型类别无效或已变更，请按类别新建模型")
        item = dict(type=kind, provider=field(d, "provider"), model=field(d, "model", 256),
                    url=field(d, "url", 1000, kind == "chat"))
        if kind != "chat" and item["provider"] != "openai":
            raise ValueError("该类别不支持此接口协议")
        key = field(d, "api_key", 4096, True)
        env_name = field(d, "api_key_env", 128, True) or old.get("api_key_env", "")
        if d.get("clear_key"):
            env_name = ""
        if env_name and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", env_name):
            raise ValueError("api_key_env 须为合法环境变量名")
        if env_name and env_name!="LATTICE_SILICONFLOW_KEY" and not env_name.startswith("LATTICE_MODEL_KEY"):
            raise ValueError("api_key_env 只接受 LATTICE_MODEL_KEY 前缀（兼容 LATTICE_SILICONFLOW_KEY）")
        if key and os.name != "nt":
            raise ValueError("Linux 不明文保存 API Key，请填写 api_key_env 环境变量名并通过环境注入密钥")
        if env_name:
            key = os.environ.get(env_name, "")
        elif not key and not d.get("clear_key") and old.get("key"):
            if any(old[k] != item[k] for k in ("url", "provider")):
                raise ValueError("服务地址或协议已变更，请重新填写密钥，或勾选清空密钥")
            key = secret(old["key"], True)
        item["api_key_env"] = env_name
        if key and (not key.isascii() or not key.isprintable()):
            raise ValueError("API 密钥格式不正确")
        item["api_key"] = key
        if kind == "chat":
            for name, default, low, high in (("context_tokens", 32768, 4096, 2000000),
                                              ("output_tokens", 4096, 512, 32768)):
                raw = d.get(name, old.get(name, default))
                try:
                    value = int(raw)
                    if isinstance(raw, bool) or str(value) != str(raw) or not low <= value <= high:
                        raise ValueError
                except (TypeError, ValueError, OverflowError):
                    raise ValueError(f"{name} 须为 {low} 至 {high} 的整数") from None
                item[name] = value
            if item["output_tokens"] >= item["context_tokens"] // 2:
                raise ValueError("输出预留须小于上下文容量的一半")
            parameter = d.get('output_parameter', old.get('output_parameter', 'max_tokens'))
            if parameter not in ('max_tokens', 'max_completion_tokens'):
                raise ValueError('输出限制参数无效')
            usage = d.get('stream_usage', old.get('stream_usage', False))
            if not isinstance(usage, bool):
                raise ValueError('流式用量设置须为布尔值')
            item.update(output_parameter=parameter, stream_usage=usage)
            engine._endpoint(item)
        elif kind == "embedding":
            _Embedder(item)
        else:
            model_services.validate(item)
        return item

    def test(self, d):
        try:
            return self._test(d)
        except Exception as exc:
            raise RuntimeError(friendly_error(exc)) from None

    def _test(self, d):
        cfg = self._draft(d)
        if cfg["type"] == "chat":
            engine.run(cfg, [{"role": "user", "content": "请只回复 OK"}])
            return "对话接口连接成功"
        if cfg["type"] == "embedding":
            vector = _Embedder(cfg).encode(["连接测试"])[0]
            return f"向量接口连接成功 · {len(vector)} 维"
        return model_services.probe(cfg)

    def _source(self, ident):
        ident = field({"id": ident}, "id")
        item = self.db.get("model", ident)
        if item.get("provider") != "openai":
            raise ValueError("请选择已保存的 OpenAI 兼容服务，其他协议请手动添加模型")
        return item

    def discover(self, ident):
        return model_discovery.discover(credentials(self._source(ident)))

    def import_models(self, ident, model_ids, kind=None):
        # Import is local only. Validate the complete selection before any writes.
        if not isinstance(model_ids, list) or not 1 <= len(model_ids) <= 200:
            raise ValueError("请每次选择 1 到 200 个模型")
        selected = []
        for model in model_ids:
            model = field({"model": model}, "model", 256)
            if not model.isprintable():
                raise ValueError("模型 ID 格式无效")
            if model not in selected:
                selected.append(model)
        with self.db.lock:
            source = self._source(ident)
            kind = kind if kind is not None else source.get("type", "chat")
            if kind not in TYPES:
                raise ValueError("模型类别无效")
            config = credentials(source)
            existing = self.db.all("model")
            names = {item["name"].casefold() for item in existing}
            same_models = set()
            for item in existing:
                if (item.get("provider") == source["provider"] and
                        model_discovery.base_url(item) == model_discovery.base_url(source) and
                        item.get("type", "chat") == kind):
                    try:
                        if credentials(item)["api_key"] == config["api_key"]:
                            same_models.add(item["model"])
                    except ValueError:
                        pass
            created, skipped = [], []
            for model in selected:
                if model in same_models:
                    skipped.append(model)
                    continue
                # Run the usual protocol and category validation without a request.
                item = self._draft(dict(type=kind, provider=source["provider"], model=model,
                                        url=model_discovery.base_url(source), api_key=config["api_key"]))
                item.pop("api_key")
                base = (source["name"] + " · " + model)[:60]
                name, suffix = base, 1
                while name.casefold() in names:
                    suffix += 1
                    tail = " (" + str(suffix) + ")"
                    name = base[:60-len(tail)] + tail
                names.add(name.casefold())
                item.update(id=uid(), name=name, revision=uid(), key=source.get("key", ""), api_key_env=source.get("api_key_env", ""))
                created.append(item)
            self.db.put_many("model", created)
        return {"ids": [item["id"] for item in created], "skipped": skipped}

    def save(self, d, identity):
        item = dict(self._draft(d), **identity, revision=uid())
        active = item["type"] == "embedding" and self.active("embedding") == item["id"]
        embedder = _Embedder(item) if active else None
        item["key"] = "" if item.get("api_key_env") else secret(item.pop("api_key"))
        item.pop("api_key", None)
        self.db.put("model", item)
        if active:
            self.kb.set_embedder(embedder)
            self.error = ""
        return {"id": item["id"]}

    def set_active(self, d):
        kind = field(d, "type")
        ident = field(d, "id", optional=True)
        if kind not in ("embedding", "rerank") or "id" not in d:
            raise ValueError("请选择知识库向量或重排序模型")
        config = credentials(self.get(ident, kind)) if ident else {}
        if kind == "embedding":
            embedder = _Embedder(config)
        elif ident:
            model_services.validate(config)
        self.db.put("meta", dict(id=kind, model_id=ident))
        if kind == "embedding":
            self.kb.set_embedder(embedder)
            self.error = ""
        return True

    def save_embedding(self, d):
        """Support the previous single-profile API."""
        ident = ""
        if d.get("enabled") is True:
            current = self.active("embedding")
            name = self.get(current, "embedding")["name"] if current else self._free_name()
            saved = self.save(dict(d, type="embedding", provider="openai", id=current),
                              dict(id=current or uid(), name=name))
            ident = saved["id"]
        return self.set_active(dict(type="embedding", id=ident))

    def setup_status(self):
        models = []
        configured, reason = False, "尚未配置可用模型"
        for m in self.state()["models"]:
            demo = m["id"] == "local" or bool(m.get("demo"))
            models.append(dict(id=m["id"], name=m["name"], type=m.get("type", "chat"),
                               provider=m.get("provider", ""), model=m.get("model", ""),
                               has_key=bool(m.get("has_key")), demo=demo,
                               api_key_env=m.get("api_key_env", "")))
            if not demo and m.get("has_key"):
                configured, reason = True, "存在非演示模型且已配置密钥"
        if not configured:
            missing_env = next((m for m in models if not m["demo"] and m.get("api_key_env")), None)
            if missing_env:
                reason = (f"已保存模型「{missing_env['name']}」（{missing_env['model']}），但服务器尚未注入"
                          f"环境变量 {missing_env['api_key_env']}；注入并重启智枢后生效，当前只能离线演示")
            for m in models:
                if m["id"] != "local" and m["provider"] == "local":
                    try:
                        self.test(dict(id=m["id"], type=m["type"], provider="local",
                                       model=m["model"], url="", api_key=""))
                        configured, reason = True, "本地可用模型已通过连接测试"
                        break
                    except Exception:
                        pass
        return dict(needs_setup=not configured, reason=reason, models=models,
                    credential_storage="windows_dpapi" if os.name == "nt" else "environment_variable")

    def set_default(self, d):
        kind=field(d,"type"); ident=field(d,"id",optional=True)
        if kind not in ("chat","embedding","rerank"):
            raise ValueError("请选择对话、向量或重排序模型")
        if ident: self.get(ident, kind)
        if kind=="chat":
            self.db.put("meta", dict(id="default_chat", model_id=ident))
            return True
        return self.set_active(dict(type=kind, id=ident))

    def list_remote(self, d):
        provider=field(d,"provider",optional=True) or "openai"
        if provider!="openai":
            raise ValueError("拉取模型列表支持 OpenAI 兼容协议，其他协议请手动填模型 ID")
        env_name=field(d,"api_key_env",128,True)
        if env_name and env_name!="LATTICE_SILICONFLOW_KEY" and not env_name.startswith("LATTICE_MODEL_KEY"):
            raise ValueError("api_key_env 只接受 LATTICE_MODEL_KEY 前缀")
        key=field(d,"api_key",4096,True) or (os.environ.get(env_name,"") if env_name else "")
        cfg=dict(provider=provider, url=field(d,"url",1000,True), api_key=key, model="x", type="chat")
        try:
            return {"models": model_discovery.discover(cfg)}
        except Exception as exc:
            raise RuntimeError(friendly_error(exc)) from None

    def record_usage(self, model_id, tokens=0):
        rec=self.db.get("meta","model_usage",True)
        rows=[r for r in rec.get("rows",[]) if r.get("ts",0)>time.time()-7*86400][-500:]
        rows.append(dict(model_id=model_id, tokens=int(tokens or 0), ts=time.time()))
        self.db.put("meta", dict(id="model_usage", rows=rows))

    def usage_7d(self):
        out={}
        for r in self.db.get("meta","model_usage",True).get("rows",[]):
            if r.get("ts",0)<=time.time()-7*86400: continue
            u=out.setdefault(r.get("model_id",""),{"calls":0,"tokens":0})
            u["calls"]+=1; u["tokens"]+=int(r.get("tokens") or 0)
        return out

    def search(self, kb_ids, query, modes=None, limit=8):
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("检索结果数应为 1 到 100")
        ident = self.active("rerank")
        hits = self.kb.search(kb_ids, query, modes, min(100, 2 * limit) if ident else limit)
        if ident and len(hits) > 1:
            cfg = credentials(self.get(ident, "rerank"))
            hits = model_services.rerank(cfg, query, hits)
        return hits[:limit]

    def recognize(self, filename, raw, ident):
        from pathlib import PurePath
        ext = PurePath(filename).suffix.lower()
        if ext in model_services.IMAGE_EXTENSIONS:
            kind = "vllm"
        elif ext in model_services.AUDIO_EXTENSIONS:
            kind = "asr"
        else:
            raise ValueError("不支持的图片或音频格式")
        return model_services.convert(credentials(self.get(ident, kind)), filename, raw)
