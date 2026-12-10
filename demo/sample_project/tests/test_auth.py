from src.auth import get_current_user


def test_authentication_accepts_demo_token():
    user = get_current_user("demo-token")
    assert user is not None
    assert user.id == "u-1"


def test_authentication_rejects_unknown_token():
    assert get_current_user("invalid") is None
