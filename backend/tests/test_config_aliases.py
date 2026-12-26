"""模型凭据别名：HAIMACLOUD_API_HOST / HAIMACLOUD_API_Key 作为 LLM_* 的兜底。"""

from __future__ import annotations

import pytest

from app.core import config


@pytest.fixture()
def clean_model_env(tmp_path, monkeypatch):
    monkeypatch.setenv("RUOPU_SKIP_ENV_FILES", "1")
    monkeypatch.setenv("RUOPU_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("SQLITE_PATH", str(tmp_path / "test.db"))
    monkeypatch.setenv("JWT_SECRET", "test-secret")
    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", "test-token")
    for name in (
        "LLM_BASE_URL",
        "LLM_API_KEY",
        "LLM_MODEL",
        "LLM_EMBEDDING_MODEL",
        "LLM_INPUT_PRICE_PER_1K",
        "LLM_OUTPUT_PRICE_PER_1K",
        "LLM_PRICE_CURRENCY",
        "EMBEDDING_BASE_URL",
        "EMBEDDING_API_KEY",
        "HAIMACLOUD_API_HOST",
        "HAIMACLOUD_API_Key",
        "HAIMACLOUD_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def test_windows_env_aliases_fill_chat_and_embedding(clean_model_env):
    clean_model_env.setenv("HAIMACLOUD_API_HOST", "https://api.haimacloud.com/v1")
    # Windows 的 os.environ 会把变量名转成大写，这里按实际形态设置
    clean_model_env.setenv("HAIMACLOUD_API_KEY", "alias-key")
    clean_model_env.setenv("LLM_MODEL", "deepseek-v4-1-flash")
    clean_model_env.setenv("LLM_EMBEDDING_MODEL", "text-embedding-v4")

    settings = config._build_settings()

    assert settings.llm_base_url == "https://api.haimacloud.com/v1"
    assert settings.llm_api_key == "alias-key"
    assert settings.llm_configured is True
    # 未单独配置嵌入时沿用同一供应商，不需要在 .env 里重复写密钥
    assert settings.embedding_base_url == "https://api.haimacloud.com/v1"
    assert settings.embedding_api_key == "alias-key"


def test_explicit_llm_settings_win_over_windows_aliases(clean_model_env):
    clean_model_env.setenv("HAIMACLOUD_API_HOST", "https://api.haimacloud.com/v1")
    clean_model_env.setenv("HAIMACLOUD_API_KEY", "alias-key")
    clean_model_env.setenv("LLM_BASE_URL", "https://api.deepseek.com/v1")
    clean_model_env.setenv("LLM_API_KEY", "explicit-key")
    clean_model_env.setenv("LLM_MODEL", "deepseek-flash")

    settings = config._build_settings()

    assert settings.llm_base_url == "https://api.deepseek.com/v1"
    assert settings.llm_api_key == "explicit-key"
    assert settings.embedding_base_url == "https://api.deepseek.com/v1"
    assert settings.embedding_api_key == "explicit-key"


def test_separate_embedding_settings_still_override(clean_model_env):
    clean_model_env.setenv("HAIMACLOUD_API_HOST", "https://api.haimacloud.com/v1")
    clean_model_env.setenv("HAIMACLOUD_API_KEY", "alias-key")
    clean_model_env.setenv("LLM_MODEL", "deepseek-v4-1-flash")
    clean_model_env.setenv("EMBEDDING_BASE_URL", "https://embed.example.com/v1")
    clean_model_env.setenv("EMBEDDING_API_KEY", "embed-key")

    settings = config._build_settings()

    assert settings.llm_base_url == "https://api.haimacloud.com/v1"
    assert settings.llm_api_key == "alias-key"
    assert settings.embedding_base_url == "https://embed.example.com/v1"
    assert settings.embedding_api_key == "embed-key"


def test_no_model_env_stays_stub(clean_model_env):
    settings = config._build_settings()
    assert settings.llm_configured is False


def test_mixed_case_key_alias_is_accepted():
    assert config._first_env({"HAIMACLOUD_API_Key": "k"}, *config._MODEL_KEY_ALIASES) == "k"
    assert config._first_env({"HAIMACLOUD_API_KEY": "k2"}, *config._MODEL_KEY_ALIASES) == "k2"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://api.haimacloud.com/v1", "https://api.haimacloud.com/v1"),
        ("https://api.haimacloud.com/v1/", "https://api.haimacloud.com/v1"),
        ("https://api.haimacloud.com", "https://api.haimacloud.com/v1"),
        ("api.haimacloud.com", "https://api.haimacloud.com/v1"),
        ("http://127.0.0.1:18080/v1", "http://127.0.0.1:18080/v1"),
    ],
)
def test_provider_host_normalization(raw, expected):
    assert config._normalize_provider_host(raw) == expected


def test_platform_reference_price_requires_both_sides(clean_model_env):
    clean_model_env.setenv("LLM_MODEL", "deepseek-v4-1-flash")
    clean_model_env.setenv("LLM_INPUT_PRICE_PER_1K", "0.002")
    clean_model_env.setenv("LLM_OUTPUT_PRICE_PER_1K", "0.008")
    clean_model_env.setenv("LLM_PRICE_CURRENCY", "cny")
    settings = config._build_settings()
    assert settings.llm_price_configured is True
    assert settings.llm_input_price_per_1k == 0.002
    assert settings.llm_output_price_per_1k == 0.008
    assert settings.llm_price_currency == "CNY"

    clean_model_env.delenv("LLM_OUTPUT_PRICE_PER_1K")
    partial = config._build_settings()
    assert partial.llm_price_configured is False


def test_negative_reference_price_is_rejected_to_zero(clean_model_env):
    clean_model_env.setenv("LLM_INPUT_PRICE_PER_1K", "-1")
    clean_model_env.setenv("LLM_OUTPUT_PRICE_PER_1K", "0.008")
    settings = config._build_settings()
    assert settings.llm_input_price_per_1k == 0.0
