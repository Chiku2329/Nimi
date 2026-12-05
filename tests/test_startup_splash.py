from pathlib import Path


def test_pwa_does_not_add_a_second_full_screen_startup_overlay():
    script = (Path(__file__).resolve().parents[1] / "public" / "pwa.js").read_text(
        encoding="utf-8"
    )
    assert "No custom full-screen startup overlay" in script
    assert "nimi-splash" not in script
    assert "window.setTimeout(finish, 900)" not in script


def test_guest_auth_recovery_timeout_is_scoped_to_login_callback():
    script = (Path(__file__).resolve().parents[1] / "public" / "pwa.js").read_text(
        encoding="utf-8"
    )
    assert 'window.location.pathname !== "/login/callback"' in script
    assert 'window.location.replace("/guest-auth")' in script
