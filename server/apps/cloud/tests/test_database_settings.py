from config.settings import _database_config


def test_supabase_pooler_url_keeps_ssl_and_decodes_password():
    config = _database_config(
        "postgresql://postgres.project:pa%40ss@aws-0-ap-southeast-1.pooler.supabase.com:5432/postgres?sslmode=require"
    )

    assert config["USER"] == "postgres.project"
    assert config["PASSWORD"] == "pa@ss"
    assert config["HOST"] == "aws-0-ap-southeast-1.pooler.supabase.com"
    assert config["NAME"] == "postgres"
    assert config["OPTIONS"]["sslmode"] == "require"
    assert config["CONN_HEALTH_CHECKS"] is True


def test_unencoded_brackets_in_password_are_kept_literally():
    config = _database_config(
        "postgresql://postgres.project:pa[ss]@aws-0-ap-southeast-1.pooler.supabase.com:5432/postgres"
    )

    assert config["PASSWORD"] == "pa[ss]"
    assert config["HOST"] == "aws-0-ap-southeast-1.pooler.supabase.com"


def test_sslmode_can_be_overridden_for_a_local_postgres(monkeypatch):
    monkeypatch.setenv("VTW_SERVER_DB_SSLMODE", "disable")

    config = _database_config("postgresql://user:pass@localhost:5432/vtw")

    assert config["OPTIONS"]["sslmode"] == "disable"
