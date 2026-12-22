-- -----------------------------------------------------------------
-- vkj (juliaanne) -> ukj (gregooriuse) kuupäeva teisendus
-- Vastab täpselt varasemale Case/When loogikale models.py-s:
--   > 1918-01-31  -> muutmata (Eesti läks üle 1918-02-01)
--   > 1900-02-28  -> +13 päeva
--   > 1800-02-28  -> +12 päeva
--   > 1700-02-28  -> +11 päeva
--   > 1582-10-05  -> +10 päeva
--   muidu         -> muutmata
-- -----------------------------------------------------------------
CREATE OR REPLACE FUNCTION wiki_ukj(d date)
RETURNS date
LANGUAGE sql
IMMUTABLE
PARALLEL SAFE
RETURNS NULL ON NULL INPUT
AS $$
    SELECT CASE
        WHEN d > DATE '1918-01-31' THEN d
        WHEN d > DATE '1900-02-28' THEN d + 13
        WHEN d > DATE '1800-02-28' THEN d + 12
        WHEN d > DATE '1700-02-28' THEN d + 11
        WHEN d > DATE '1582-10-05' THEN d + 10
        ELSE d
    END;
$$;

COMMENT ON FUNCTION wiki_ukj(date) IS
    'Teisendab vkj (juliaanse) kuupäeva ukj (gregooriuse) kuupäevaks.';

-- -----------------------------------------------------------------
-- Kuupäev vastavalt kasutaja kalendrivalikule ('ukj' | 'vkj')
-- -----------------------------------------------------------------
CREATE OR REPLACE FUNCTION wiki_hist_date(d date, calendar_system text)
RETURNS date
LANGUAGE sql
IMMUTABLE
PARALLEL SAFE
AS $$
    SELECT CASE WHEN calendar_system = 'ukj' THEN wiki_ukj(d) ELSE d END;
$$;

-- -----------------------------------------------------------------
-- Aasta kuupäevast, tagavaraks hist_year / hist_endyear, muidu 0
--   vaste: Coalesce('dob__year', 'hist_year', 0)
-- -----------------------------------------------------------------
CREATE OR REPLACE FUNCTION wiki_year(d date, fallback_year integer)
RETURNS integer
LANGUAGE sql
IMMUTABLE
PARALLEL SAFE
AS $$
    SELECT COALESCE(EXTRACT(YEAR FROM d)::integer, fallback_year, 0);
$$;

-- -----------------------------------------------------------------
-- Artikli järjestusvõti: 'YYYYMMDDiiiiiii'
--   vaste: Concat(LPad(...4), LPad(...2), LPad(...2), LPad(id, 7))
-- -----------------------------------------------------------------
CREATE OR REPLACE FUNCTION wiki_search_index(
    d           date,
    fallback_year  integer,
    fallback_month integer,
    obj_id      integer
)
RETURNS text
LANGUAGE sql
IMMUTABLE
PARALLEL SAFE
AS $$
    SELECT lpad(COALESCE(EXTRACT(YEAR  FROM d)::integer, fallback_year,  0)::text, 4, '0')
        || lpad(COALESCE(EXTRACT(MONTH FROM d)::integer, fallback_month, 0)::text, 2, '0')
        || lpad(COALESCE(EXTRACT(DAY   FROM d)::integer, 0)::text,                 2, '0')
        || lpad(COALESCE(obj_id, 0)::text,                                         7, '0');
$$;
