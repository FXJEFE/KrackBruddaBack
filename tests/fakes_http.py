"""Injectable HTTP stand-in for collector tests."""
import json


class FakeHttp:
    def __init__(self, routes=None):
        self.routes = routes or {}
        self.calls = []

    def _match(self, url):
        self.calls.append(url)
        for key, val in self.routes.items():
            if key in url:
                if isinstance(val, Exception):
                    raise val
                return val() if callable(val) else val
        raise RuntimeError("no mock for " + url)

    def get_json(self, url, headers=None, timeout=20, host=None):
        return self._match(url)

    def post_form(self, url, form, headers=None, timeout=20, host=None):
        return self._match(url)

    def post_json(self, url, payload, headers=None, timeout=20, host=None):
        return self._match(url)


def dumps(obj):
    return json.dumps(obj)
