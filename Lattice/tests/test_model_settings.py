"""Model settings page backend: defaults, env keys, friendly errors, usage."""
import os, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from catalog import friendly_error
from desk import Desk

URL="http://127.0.0.1:1/v1"
class ModelSettingsTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, LATTICE_MODEL_KEY_TEST="k-test",
            LATTICE_SILICONFLOW_KEY="k-sf", LATTICE_EMBED_BASE_URL="", LATTICE_EMBED_MODEL=""))
        self.home=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.desk=Desk(self.home, sample=False); self.addCleanup(self.desk.close)
    def save(self,kind="chat",**kw):
        d=dict(name="M-"+kind+kw.get("model",""),type=kind,model=kw.pop("model","m1"),url=URL,
               provider="openai",api_key="",api_key_env="LATTICE_MODEL_KEY_TEST"); d.update(kw)
        return self.desk.call("save_model",d)["id"]
    def test_01_state_key_source_no_key_leak(self):
        self.save(); st=self.desk.call("state",{})
        m=[x for x in st["models"] if x["id"]!="local"][0]
        self.assertTrue(m["has_key"]); self.assertEqual(m["key_source"],"env:LATTICE_MODEL_KEY_TEST")
        self.assertNotIn("k-test",repr(st))
    def test_02_env_prefix_rejected(self):
        with self.assertRaises(Exception): self.save(api_key_env="OTHER_KEY")
    def test_03_siliconflow_env_compat(self):
        self.save("embedding",api_key_env="LATTICE_SILICONFLOW_KEY")
    def test_04_set_default_chat(self):
        a=self.save(model="a"); b=self.save(model="b")
        self.desk.call("model_set_default",{"type":"chat","id":b})
        st=self.desk.call("state",{}); self.assertEqual(st["defaults"]["chat"],b)
        self.assertEqual(self.desk._default_model_id(),b)
    def test_05_set_default_embedding_rerank(self):
        e=self.save("embedding"); r=self.save("rerank")
        self.desk.call("model_set_default",{"type":"embedding","id":e})
        self.desk.call("model_set_default",{"type":"rerank","id":r})
        st=self.desk.call("state",{})
        self.assertEqual((st["defaults"]["embedding"],st["defaults"]["rerank"]),(e,r))
    def test_06_friendly_errors(self):
        for raw,word in [("HTTP 401","密钥"),("404","不存在"),("429","频繁"),
                         ("timed out","超时"),("getaddrinfo failed","DNS"),("SSL certificate","TLS")]:
            self.assertIn(word,friendly_error(RuntimeError(raw)))
    def test_07_list_remote_provider_guard(self):
        with self.assertRaises(Exception):
            self.desk.call("model_list_remote",{"provider":"anthropic","url":URL})
    def test_08_list_remote_env_prefix(self):
        with self.assertRaises(Exception):
            self.desk.call("model_list_remote",{"provider":"openai","url":URL,"api_key_env":"X_KEY"})
    def test_09_usage_7d(self):
        mid=self.save(); self.desk.catalog.record_usage(mid,120); self.desk.catalog.record_usage(mid,30)
        m=[x for x in self.desk.call("state",{})["models"] if x["id"]==mid][0]
        self.assertEqual(m["usage_7d"],{"calls":2,"tokens":150})
    def test_10_setup_status_bar_data(self):
        self.save(); st=self.desk.call("setup_status",{})
        self.assertFalse(st["needs_setup"]); self.assertTrue(st["models"])
if __name__=="__main__": unittest.main()
