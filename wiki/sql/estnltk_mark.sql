-- estnltk_esc: HTML-escape one text slice.
-- Slices are escaped individually so character offsets stay valid.
CREATE OR REPLACE FUNCTION estnltk_esc(t text) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE STRICT AS $$
  SELECT replace(replace(replace(replace(replace(
         t, '&','&amp;'), '<','&lt;'), '>','&gt;'), '"','&quot;'), '''','&#39;');
$$;
COMMENT ON FUNCTION estnltk_esc(text) IS 'HTML escape helper for estnltk_mark()';

-- estnlk_mark: HTML-mark query results in text
CREATE OR REPLACE FUNCTION estnltk_mark(
    txt        text,
    lmap       jsonb,
    q          text[],
    start_sel  text    DEFAULT '<mark>',
    stop_sel   text    DEFAULT '</mark>',
    gap        int     DEFAULT 1,
    do_escape  boolean DEFAULT true,
    prefix     boolean DEFAULT true
) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE STRICT AS $$
WITH
hits AS (
    SELECT (e->>0)::int AS s, (e->>1)::int AS en
    FROM   jsonb_array_elements(lmap) AS e
    WHERE  EXISTS (
        SELECT 1
        FROM   jsonb_array_elements_text(e->2) AS l,
               unnest(q) AS qq
        WHERE  l = qq OR (prefix AND l LIKE qq || '%')
    )
),
-- LEVEL 1: running max of end offsets (handles spans nested in earlier ones)
running AS (
    SELECT s, en,
           max(en) OVER (ORDER BY s, en
                         ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS run_max
    FROM   hits
),
-- LEVEL 2: lag() over the already-materialised run_max column  <-- was the nesting bug
flagged AS (
    SELECT s, en,
           CASE WHEN lag(run_max) OVER (ORDER BY s, en) IS NULL
                  OR s - lag(run_max) OVER (ORDER BY s, en) > gap
                THEN 1 ELSE 0 END AS new_grp
    FROM   running
),
-- LEVEL 3: running sum of the flags = group id
grouped AS (
    SELECT s, en, sum(new_grp) OVER (ORDER BY s, en) AS grp
    FROM   flagged
),
merged AS (
    SELECT min(s) AS s, max(en) AS en
    FROM   grouped
    GROUP  BY grp
),
-- LEVEL 4: previous span's end, so we can emit the untouched gap text
spans AS (
    SELECT s, en, coalesce(lag(en) OVER (ORDER BY s), 0) AS prev
    FROM   merged
),
parts AS (
    SELECT s,
           CASE WHEN do_escape THEN estnltk_esc(substr(txt, prev + 1, s - prev))
                ELSE substr(txt, prev + 1, s - prev) END
        || start_sel
        || CASE WHEN do_escape THEN estnltk_esc(substr(txt, s + 1, en - s))
                ELSE substr(txt, s + 1, en - s) END
        || stop_sel AS chunk
    FROM   spans
),
tail AS (
    SELECT CASE WHEN do_escape THEN estnltk_esc(substr(txt, coalesce(max(en), 0) + 1))
                ELSE substr(txt, coalesce(max(en), 0) + 1) END AS rest
    FROM   merged
)
SELECT coalesce((SELECT string_agg(chunk, '' ORDER BY s) FROM parts), '')
    || (SELECT rest FROM tail);
$$;

-- Keep estnltk_mark as the "whole text" primitive and build the condensed view on top
-- the two can't drift apart
CREATE OR REPLACE FUNCTION estnltk_headline(
    txt text, lmap jsonb, q text[], radius int DEFAULT 60, max_frag int DEFAULT 3
) RETURNS text LANGUAGE sql IMMUTABLE PARALLEL SAFE STRICT AS $$
  -- mark everything first, then cut windows around '<mark>' positions
  WITH marked AS (SELECT estnltk_mark(txt, lmap, q) AS m)
  SELECT CASE WHEN position('<mark>' in m) = 0
              THEN left(m, radius * 2) || '…'
              ELSE '…' || substr(m, greatest(position('<mark>' in m) - radius, 1),
                                 radius * 2 * max_frag) || '…'
         END
  FROM marked;
$$;