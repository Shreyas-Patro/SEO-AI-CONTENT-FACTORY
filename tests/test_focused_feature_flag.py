import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

def test_feature_flag_default_off(monkeypatch):
    """Flag must be off by default so it doesn't affect existing cluster runs."""
    import config_loader
    monkeypatch.setattr(config_loader, "cfg", {})  # empty config = no features block
    assert config_loader.is_feature_enabled("focused_article_mode") is False

def test_feature_flag_on(monkeypatch):
    import config_loader
    monkeypatch.setattr(config_loader, "cfg", {
        "features": {"focused_article_mode": True}
    })
    assert config_loader.is_feature_enabled("focused_article_mode") is True

def test_feature_flag_unknown_key(monkeypatch):
    import config_loader
    monkeypatch.setattr(config_loader, "cfg", {
        "features": {"focused_article_mode": True}
    })
    assert config_loader.is_feature_enabled("nonexistent_flag") is False
