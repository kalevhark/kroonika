-- =====================================================================
--  Kalendriarvutuse funktsionaalsed indeksid
--  Kõik hist_date / hist_enddate veerud, mõlemas kalendriteekonnas.
--
--  Eeldus: migratsioon 00XX_calendar_sql_functions on rakendatud ning
--  wiki_ukj() / wiki_search_index() on IMMUTABLE - vastasel juhul
--  CREATE INDEX ebaõnnestub veaga "functions in index expression must
--  be marked IMMUTABLE".
--
--  NB! EXTRACT(...) vorm on tahtlik. Django genereerib __month jaoks
--      EXTRACT('month' FROM col). Alates PostgreSQL 14-st tagastab
--      EXTRACT numeric ja date_part() double precision - need EI OLE
--      sama avaldis ja date_part()-ga loodud indeks jääks kasutamata.
-- =====================================================================


-- ---------------------------------------------------------------------
-- 1. ukj teekond (calendar_system='ukj') - vaikevalik
-- ---------------------------------------------------------------------

-- wiki_artikkel: Lood - DaatumitegaManager + search_index
-- dob ukj: vahemikud, ORDER BY, __year (Django teeb BETWEEN)
CREATE INDEX IF NOT EXISTS wiki_artikkel_date_ukj_idx
    ON wiki_artikkel (wiki_ukj(hist_date));
-- dob__month ukj: sel_kuul()
CREATE INDEX IF NOT EXISTS wiki_artikkel_date_ukj_month_idx
    ON wiki_artikkel (EXTRACT(MONTH FROM wiki_ukj(hist_date)));
-- doe ukj: vahemikud, ORDER BY, __year (Django teeb BETWEEN)
CREATE INDEX IF NOT EXISTS wiki_artikkel_enddate_ukj_idx
    ON wiki_artikkel (wiki_ukj(hist_enddate));
-- doe__month ukj: sel_kuul()
CREATE INDEX IF NOT EXISTS wiki_artikkel_enddate_ukj_month_idx
    ON wiki_artikkel (EXTRACT(MONTH FROM wiki_ukj(hist_enddate)));

-- wiki_isik: Isikud - DaatumitegaManager
-- dob ukj: vahemikud, ORDER BY, __year (Django teeb BETWEEN)
CREATE INDEX IF NOT EXISTS wiki_isik_date_ukj_idx
    ON wiki_isik (wiki_ukj(hist_date));
-- dob__month ukj: sel_kuul()
CREATE INDEX IF NOT EXISTS wiki_isik_date_ukj_month_idx
    ON wiki_isik (EXTRACT(MONTH FROM wiki_ukj(hist_date)));
-- doe ukj: vahemikud, ORDER BY, __year (Django teeb BETWEEN)
CREATE INDEX IF NOT EXISTS wiki_isik_enddate_ukj_idx
    ON wiki_isik (wiki_ukj(hist_enddate));
-- doe__month ukj: sel_kuul()
CREATE INDEX IF NOT EXISTS wiki_isik_enddate_ukj_month_idx
    ON wiki_isik (EXTRACT(MONTH FROM wiki_ukj(hist_enddate)));

-- wiki_objekt: Kohad - DaatumitegaManager
-- dob ukj: vahemikud, ORDER BY, __year (Django teeb BETWEEN)
CREATE INDEX IF NOT EXISTS wiki_objekt_date_ukj_idx
    ON wiki_objekt (wiki_ukj(hist_date));
-- dob__month ukj: sel_kuul()
CREATE INDEX IF NOT EXISTS wiki_objekt_date_ukj_month_idx
    ON wiki_objekt (EXTRACT(MONTH FROM wiki_ukj(hist_date)));
-- doe ukj: vahemikud, ORDER BY, __year (Django teeb BETWEEN)
CREATE INDEX IF NOT EXISTS wiki_objekt_enddate_ukj_idx
    ON wiki_objekt (wiki_ukj(hist_enddate));
-- doe__month ukj: sel_kuul()
CREATE INDEX IF NOT EXISTS wiki_objekt_enddate_ukj_month_idx
    ON wiki_objekt (EXTRACT(MONTH FROM wiki_ukj(hist_enddate)));

-- wiki_organisatsioon: Asutised - DaatumitegaManager
-- dob ukj: vahemikud, ORDER BY, __year (Django teeb BETWEEN)
CREATE INDEX IF NOT EXISTS wiki_organisatsioon_date_ukj_idx
    ON wiki_organisatsioon (wiki_ukj(hist_date));
-- dob__month ukj: sel_kuul()
CREATE INDEX IF NOT EXISTS wiki_organisatsioon_date_ukj_month_idx
    ON wiki_organisatsioon (EXTRACT(MONTH FROM wiki_ukj(hist_date)));
-- doe ukj: vahemikud, ORDER BY, __year (Django teeb BETWEEN)
CREATE INDEX IF NOT EXISTS wiki_organisatsioon_enddate_ukj_idx
    ON wiki_organisatsioon (wiki_ukj(hist_enddate));
-- doe__month ukj: sel_kuul()
CREATE INDEX IF NOT EXISTS wiki_organisatsioon_enddate_ukj_month_idx
    ON wiki_organisatsioon (EXTRACT(MONTH FROM wiki_ukj(hist_enddate)));

-- ---------------------------------------------------------------------
-- 2. vkj teekond (calendar_system='vkj') - teisenduseta veerud
-- ---------------------------------------------------------------------

-- wiki_artikkel: Lood - DaatumitegaManager + search_index
-- dob vkj: vahemikud, ORDER BY, __year
CREATE INDEX IF NOT EXISTS wiki_artikkel_date_vkj_idx
    ON wiki_artikkel (hist_date);
-- dob__month vkj: sel_kuul()
CREATE INDEX IF NOT EXISTS wiki_artikkel_date_vkj_month_idx
    ON wiki_artikkel (EXTRACT(MONTH FROM hist_date));
-- doe vkj: vahemikud, ORDER BY, __year
CREATE INDEX IF NOT EXISTS wiki_artikkel_enddate_vkj_idx
    ON wiki_artikkel (hist_enddate);
-- doe__month vkj: sel_kuul()
CREATE INDEX IF NOT EXISTS wiki_artikkel_enddate_vkj_month_idx
    ON wiki_artikkel (EXTRACT(MONTH FROM hist_enddate));

-- wiki_isik: Isikud - DaatumitegaManager
-- dob vkj: vahemikud, ORDER BY, __year
CREATE INDEX IF NOT EXISTS wiki_isik_date_vkj_idx
    ON wiki_isik (hist_date);
-- dob__month vkj: sel_kuul()
CREATE INDEX IF NOT EXISTS wiki_isik_date_vkj_month_idx
    ON wiki_isik (EXTRACT(MONTH FROM hist_date));
-- doe vkj: vahemikud, ORDER BY, __year
CREATE INDEX IF NOT EXISTS wiki_isik_enddate_vkj_idx
    ON wiki_isik (hist_enddate);
-- doe__month vkj: sel_kuul()
CREATE INDEX IF NOT EXISTS wiki_isik_enddate_vkj_month_idx
    ON wiki_isik (EXTRACT(MONTH FROM hist_enddate));

-- wiki_objekt: Kohad - DaatumitegaManager
-- dob vkj: vahemikud, ORDER BY, __year
CREATE INDEX IF NOT EXISTS wiki_objekt_date_vkj_idx
    ON wiki_objekt (hist_date);
-- dob__month vkj: sel_kuul()
CREATE INDEX IF NOT EXISTS wiki_objekt_date_vkj_month_idx
    ON wiki_objekt (EXTRACT(MONTH FROM hist_date));
-- doe vkj: vahemikud, ORDER BY, __year
CREATE INDEX IF NOT EXISTS wiki_objekt_enddate_vkj_idx
    ON wiki_objekt (hist_enddate);
-- doe__month vkj: sel_kuul()
CREATE INDEX IF NOT EXISTS wiki_objekt_enddate_vkj_month_idx
    ON wiki_objekt (EXTRACT(MONTH FROM hist_enddate));

-- wiki_organisatsioon: Asutised - DaatumitegaManager
-- dob vkj: vahemikud, ORDER BY, __year
CREATE INDEX IF NOT EXISTS wiki_organisatsioon_date_vkj_idx
    ON wiki_organisatsioon (hist_date);
-- dob__month vkj: sel_kuul()
CREATE INDEX IF NOT EXISTS wiki_organisatsioon_date_vkj_month_idx
    ON wiki_organisatsioon (EXTRACT(MONTH FROM hist_date));
-- doe vkj: vahemikud, ORDER BY, __year
CREATE INDEX IF NOT EXISTS wiki_organisatsioon_enddate_vkj_idx
    ON wiki_organisatsioon (hist_enddate);
-- doe__month vkj: sel_kuul()
CREATE INDEX IF NOT EXISTS wiki_organisatsioon_enddate_vkj_month_idx
    ON wiki_organisatsioon (EXTRACT(MONTH FROM hist_enddate));

-- ---------------------------------------------------------------------
-- 3. Artikli järjestusvõti (search_index)
-- ---------------------------------------------------------------------

-- wiki_artikkel: Lood - DaatumitegaManager + search_index
-- daatumitega() ORDER BY search_index, kalender=ukj
CREATE INDEX IF NOT EXISTS wiki_artikkel_search_index_ukj_idx
    ON wiki_artikkel (wiki_search_index(wiki_ukj(hist_date), hist_year, hist_month, id));
-- daatumitega() ORDER BY search_index, kalender=vkj
CREATE INDEX IF NOT EXISTS wiki_artikkel_search_index_vkj_idx
    ON wiki_artikkel (wiki_search_index(hist_date, hist_year, hist_month, id));

-- Statistika planeerijale
ANALYZE wiki_artikkel;
ANALYZE wiki_isik;
ANALYZE wiki_objekt;
ANALYZE wiki_organisatsioon;
