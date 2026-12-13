

def test_route_key_read_from_dotenv_without_exporting(tmp_path, monkeypatch):
    import os
    from fincore.llm import pool as pool_mod
    env = tmp_path / ".env"
    env.write_text("MY_ROUTE_KEY=sk-test-123\n", encoding="utf-8")
    monkeypatch.setenv("ENV_FILE", str(env))
    monkeypatch.delenv("MY_ROUTE_KEY", raising=False)
    route = pool_mod.parse_routes('[{"name":"r","base_url":"https://x.example/v1","model":"m","api_key_env":"MY_ROUTE_KEY"}]')[0]
    p = pool_mod.ProviderPool([route])
    assert p._key(route) == "sk-test-123" and "MY_ROUTE_KEY" not in os.environ
