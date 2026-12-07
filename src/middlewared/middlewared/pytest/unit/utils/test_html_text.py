import pytest

from middlewared.utils.html_text import html_to_text


@pytest.mark.parametrize(
    "html,text",
    [
        (
            "TrueNAS @ nas<br><br>Current alerts:\n<ul><li>CRITICAL - Pool <b>tank</b> is &amp; was bad</li>\n"
            "<li>INFO - Disks:<ul><li>sda</li><li>sdb</li></ul></li>\n</ul>\n",
            "TrueNAS @ nas\n\nCurrent alerts:\n* CRITICAL - Pool tank is & was bad\n* INFO - Disks:\n  * sda\n  * sdb",
        ),
        (
            'See <a href="https://example.com/x" target="_blank">the docs</a> or <a href="https://a.b">https://a.b</a>.',
            "See the docs (https://example.com/x) or https://a.b.",
        ),
        ("<style>p { color: red; }</style><p>one</p><p>two</p>", "one\n\ntwo"),
    ],
)
def test_html_to_text(html, text):
    assert html_to_text(html) == text
