from django.template import Context, Template
from django.test import SimpleTestCase, override_settings
from django.utils.safestring import SafeString

from yourapp.templatetags.highlight import (
    _parse_arg,
    mark_headline_filter as mark_headline,
    mark_matches_filter as mark_matches,
)

BODY = (
    "Esimene lause on igav sissejuhatus ilma sisuta. " * 2
    + "Siin räägitakse [peidetud linn] sellest, kuidas linnavalitsus ja "
    "linnavolikogu koos töötavad. Lõpp."
)


class ParseArgTests(SimpleTestCase):
    """The '::' argument packing — filters take only one argument."""

    def test_patterns_only(self):
        self.assertEqual(_parse_arg("linn\\w* Tallinn"), ("linn\\w* Tallinn", 160, 30, "…"))

    def test_all_options(self):
        self.assertEqual(_parse_arg("linn::200::40::..."), ("linn", 200, 40, "..."))

    def test_partial_options(self):
        self.assertEqual(_parse_arg("linn::200"), ("linn", 200, 30, "…"))

    def test_invalid_int_falls_back_to_default(self):
        self.assertEqual(_parse_arg("linn::abc"), ("linn", 160, 30, "…"))

    def test_empty_slot_keeps_default(self):
        self.assertEqual(_parse_arg("linn::::50"), ("linn", 160, 50, "…"))

    def test_none_arg(self):
        self.assertEqual(_parse_arg(None), ("", 160, 30, "…"))


class MarkMatchesTests(SimpleTestCase):

    def test_marks_all_matches(self):
        self.assertEqual(
            mark_matches("Tallinn on [Tallinn linn] suur linn.", "linn\\w* Tallinn"),
            "<mark>Tallinn</mark> on [Tallinn linn] suur <mark>linn</mark>.",
        )

    def test_case_insensitive(self):
        self.assertEqual(
            mark_matches("linn LINN Linn", "linn"),
            "<mark>linn</mark> <mark>LINN</mark> <mark>Linn</mark>",
        )

    def test_escapes_html_around_marks(self):
        self.assertEqual(mark_matches("a & b < c", "b"), "a &amp; <mark>b</mark> &lt; c")

    def test_invalid_regex_treated_as_literal(self):
        self.assertEqual(mark_matches("vigane ( regex", "("), "vigane <mark>(</mark> regex")

    def test_regex_alternation(self):
        self.assertEqual(
            mark_matches("Tere maailm", "tere|maailm"),
            "<mark>Tere</mark> <mark>maailm</mark>",
        )

    def test_overlapping_matches_merged_not_nested(self):
        out = mark_matches("üleminek linnast linna", "linna linnast")
        self.assertEqual(out, "üleminek <mark>linnast</mark> <mark>linna</mark>")
        self.assertNotIn("<mark><mark>", out)

    # --- bracket handling -------------------------------------------------

    def test_bracketed_fragment_never_marked(self):
        self.assertEqual(mark_matches("[ainult sulgudes]", "ainult"), "[ainult sulgudes]")

    def test_marks_outside_brackets_only(self):
        self.assertEqual(
            mark_matches("väljas [sees] väljas", "väljas sees"),
            "<mark>väljas</mark> [sees] <mark>väljas</mark>",
        )

    def test_multiple_bracket_fragments(self):
        self.assertEqual(mark_matches("a [b] c [d] e", "b d"), "a [b] c [d] e")

    # --- edge cases -------------------------------------------------------

    def test_empty_pattern_returns_text(self):
        self.assertEqual(mark_matches("abc", ""), "abc")

    def test_whitespace_only_pattern(self):
        self.assertEqual(mark_matches("abc", "   "), "abc")

    def test_empty_match_pattern_ignored(self):
        self.assertEqual(mark_matches("tekst", "x*"), "tekst")

    def test_none_value(self):
        self.assertEqual(mark_matches(None, "linn"), "")

    def test_returns_safestring(self):
        self.assertIsInstance(mark_matches("linn", "linn"), SafeString)


class MarkHeadlineTests(SimpleTestCase):

    def test_window_around_densest_matches(self):
        self.assertEqual(
            mark_headline(BODY, "linnavalitsus linnavolikogu::120"),
            "…ilma sisuta. Siin räägitakse [peidetud linn] sellest, kuidas "
            "<mark>linnavalitsus</mark> ja <mark>linnavolikogu</mark> koos töötavad. Lõpp.",
        )

    def test_custom_ellipsis(self):
        out = mark_headline(BODY, "linnavalitsus linnavolikogu::120::10::>>>")
        self.assertTrue(out.startswith(">>>"))
        self.assertNotIn("…", out)

    def test_no_match_returns_head_of_text(self):
        self.assertEqual(mark_headline("lühike tekst", "puudub::50"), "lühike tekst")

    def test_no_match_long_text_is_truncated(self):
        out = mark_headline("a" * 300, "zzz::50")
        self.assertEqual(out, "a" * 50 + "…")

    def test_short_text_gets_no_ellipsis(self):
        self.assertEqual(mark_headline("üks kaks kolm neli", "kolm"), "üks kaks <mark>kolm</mark> neli")

    def test_match_at_start_no_leading_ellipsis(self):
        self.assertEqual(mark_headline("lühike tekst", "lühike::50"), "<mark>lühike</mark> tekst")

    def test_invalid_regex_does_not_raise(self):
        self.assertEqual(
            mark_headline(BODY, "linna( ::80"),
            "Esimene lause on igav sissejuhatus ilma sisuta. Esimene lause on igav sissejuhat…",
        )

    def test_window_edge_never_splits_bracket_fragment(self):
        text = "A" * 40 + " [HIDDEN_SECRET_TEXT_LONG] " + "vaste" + " B" * 40
        for max_len, pad in [(40, 30), (50, 40), (60, 50), (30, 25)]:
            with self.subTest(max_len=max_len, pad=pad):
                out = mark_headline(text, "vaste::%d::%d" % (max_len, pad))
                # either the whole fragment is present, or none of it
                if "HIDDEN" in out:
                    self.assertIn("[HIDDEN_SECRET_TEXT_LONG]", out)
                self.assertIn("<mark>vaste</mark>", out)

    def test_none_and_empty_value(self):
        self.assertEqual(mark_headline(None, "linn"), "")
        self.assertEqual(mark_headline("", "linn"), "")

    def test_returns_safestring(self):
        self.assertIsInstance(mark_headline("linn", "linn"), SafeString)


TEMPLATE_SETTINGS = {
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [],
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": []},
}


@override_settings(TEMPLATES=[TEMPLATE_SETTINGS])
class TemplateRenderingTests(SimpleTestCase):
    """Filters must work through the real template engine, not just as functions."""

    def render(self, tpl, **ctx):
        return Template("{% load highlight %}" + tpl).render(Context(ctx))

    def test_mark_matches_in_template(self):
        out = self.render('{{ text|mark_matches:"linn" }}', text="suur linn")
        self.assertEqual(out, "suur <mark>linn</mark>")

    def test_mark_headline_in_template(self):
        out = self.render("{{ text|mark_headline:arg }}", text=BODY,
                          arg="linnavalitsus::120")
        self.assertIn("<mark>linnavalitsus</mark>", out)

    def test_pattern_from_context_variable(self):
        out = self.render("{{ text|mark_matches:q }}", text="suur linn", q="linn")
        self.assertEqual(out, "suur <mark>linn</mark>")

    def test_output_not_double_escaped(self):
        out = self.render('{{ text|mark_matches:"b" }}', text="a & <b> c")
        self.assertIn("<mark>", out)
        self.assertNotIn("&lt;mark&gt;", out)
        self.assertIn("&amp;", out)

    def test_autoescape_off_leaves_text_raw(self):
        out = self.render(
            '{% autoescape off %}{{ text|mark_matches:"b" }}{% endautoescape %}',
            text="a & b",
        )
        self.assertEqual(out, "a & <mark>b</mark>")

    def test_chaining_with_default_filter(self):
        out = self.render('{{ text|default:""|mark_matches:"x" }}', text="")
        self.assertEqual(out, "")

    def test_missing_variable_does_not_crash(self):
        out = self.render('{{ nothing|mark_matches:"linn" }}')
        self.assertEqual(out, "")