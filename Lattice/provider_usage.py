"""Normalize reported usage without counting repeated cumulative stream frames."""


class ReportedUsage:
    def __init__(self, provider):
        self.provider = provider
        self.input = self.output = self.total = None
        self.thoughts = None

    @staticmethod
    def count(value):
        return value if type(value) is int and value >= 0 else None

    def observe(self, event):
        if self.provider == 'openai':
            usage = event.get('usage') or {}
            fields = ('prompt_tokens', 'completion_tokens', 'total_tokens')
        elif self.provider == 'anthropic':
            usage = (event.get('message') or {}).get('usage') or event.get('usage') or {}
            fields = ('input_tokens', 'output_tokens', '')
        else:
            usage = event.get('usageMetadata') or {}
            fields = ('promptTokenCount', 'candidatesTokenCount', 'totalTokenCount')
            thoughts = self.count(usage.get('thoughtsTokenCount'))
            if thoughts is not None:
                self.thoughts = thoughts
        for attr, field in zip(('input', 'output', 'total'), fields):
            value = self.count(usage.get(field))
            if value is not None:
                setattr(self, attr, value)
        if self.provider == 'anthropic' and self.count(usage.get('input_tokens')) is not None:
            # Anthropic reports cache tokens separately from input_tokens.
            self.input += sum(self.count(usage.get(k)) or 0 for k in
                              ('cache_read_input_tokens', 'cache_creation_input_tokens'))

    def data(self):
        total = self.total
        output = self.output
        if self.provider == 'gemini' and output is not None and self.thoughts is not None:
            output += self.thoughts
        if total is None and self.input is not None and output is not None:
            total = self.input + output
        return dict(input_tokens=self.input, output_tokens=output, total_tokens=total,
                    reasoning_tokens=self.thoughts,
                    reported=any(v is not None for v in (self.input, self.output, total)))
