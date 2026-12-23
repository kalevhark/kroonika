-- Regex-otsingu objektide eemaldamine
DROP INDEX IF EXISTS wiki_artikkel_haystack_vkj_trgm_idx;
DROP INDEX IF EXISTS wiki_artikkel_haystack_ukj_trgm_idx;
DROP FUNCTION IF EXISTS wiki_regex_count(text, text, text);
DROP FUNCTION IF EXISTS wiki_mark(text, text, text, text, text);
DROP FUNCTION IF EXISTS wiki_haystack(integer, text);
DROP FUNCTION IF EXISTS wiki_html_escape(text);
DROP FUNCTION IF EXISTS wiki_regex_empty(text);
DROP FUNCTION IF EXISTS wiki_regex_valid(text);
DROP FUNCTION IF EXISTS wiki_headline(text, text, text, integer, integer, text, text, text);
DROP FUNCTION IF EXISTS wiki_headline_rank(text, text, text);