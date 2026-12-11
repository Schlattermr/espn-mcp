from espn_mcp import safety


def test_clean_text_strips_invisible_and_control_characters():
    dirty = "Hi​ there‮\x00\U000e0041\U000e0042 ok"  # zero-width, bidi override, NUL, tag chars
    assert safety.clean_text(dirty) == "Hi there ok"


def test_clean_text_keeps_newlines_and_collapses_runs():
    assert safety.clean_text("a\n\n\n\n\nb") == "a\n\nb"


def test_clean_text_caps_length():
    out = safety.clean_text("x" * 10_000, max_len=100)
    assert len(out) == 100 and out.endswith("…")


def test_sanitize_cleans_nested_values_not_numbers():
    obj = {"a": ["x​y", {"b": "z\x07"}], "n": 3, "f": 1.5, "none": None, "t": True}
    assert safety.sanitize(obj) == {"a": ["xy", {"b": "z"}], "n": 3, "f": 1.5, "none": None, "t": True}


def test_sanitize_bounds_depth():
    deep: object = "x"
    for _ in range(100):
        deep = [deep]
    safety.sanitize(deep)  # must not raise RecursionError


def test_redact_known_secrets_and_cookie_patterns():
    safety.register_secrets("super-secret-value", "{AAAA-BBBB-CCCC}")
    text = "failed with super-secret-value and {AAAA-BBBB-CCCC}; espn_s2=abcdef123456; Cookie: SWID={1234ABCD-0000}"
    out = safety.redact(text)
    assert "super-secret-value" not in out and "{AAAA-BBBB-CCCC}" not in out
    assert "abcdef123456" not in out and "1234ABCD" not in out
