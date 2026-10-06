from app.core.config import Settings, load_environment


def test_dotenv_loads_values_without_overriding_process_environment(tmp_path, monkeypatch) -> None:
    dotenv_path = tmp_path / ".env"
    dotenv_path.write_text(
        "DATABASE_URL=postgresql+psycopg://from-file\n"
        "ENVIRONMENT=from-file\n"
        "DEBUG=true\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.delenv("DEBUG", raising=False)

    load_environment(dotenv_path)
    loaded = Settings.from_env()
    assert loaded.database_url == "postgresql+psycopg://from-file"
    assert loaded.environment == "from-file"
    assert loaded.debug is True

    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://from-process")
    load_environment(dotenv_path)
    assert Settings.from_env().database_url == "postgresql+psycopg://from-process"
