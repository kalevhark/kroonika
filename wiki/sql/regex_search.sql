-- =====================================================================
--  Regulaaravaldis-otsing Artikkel mudelile: yob + kirjeldus koos
--
--  wiki_regex_valid()  - kas muster on süntaktiliselt korrektne
--  wiki_regex_empty()  - kas muster sobib tühja stringiga (ohtlik 'g' puhul)
--  wiki_html_escape()  - HTML varjestus enne <mark> lisamist
--  wiki_haystack()     - yob + kirjeldus üheks otsinguväljaks
--  wiki_mark()         - leitud kohtade märgistamine <mark>...</mark>
--  wiki_regex_count()  - vastete arv (järjestamiseks)
--
--  NB! PostgreSQL kasutab POSIX ARE, mitte PCRE:
--      \y = sõnapiir (mitte \b), \m algus, \M lõpp;
--      '.' sobib vaikimisi ka reavahetusega (erinevalt PCRE-st).
-- =====================================================================

CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- --------------------------------------------------- 1. mustri valideerimine

CREATE OR REPLACE FUNCTION wiki_regex_valid(pattern text)
RETURNS boolean LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE AS $$
BEGIN
    IF pattern IS NULL OR pattern = '' THEN
        RETURN false;
    END IF;
    PERFORM 'x' ~ pattern;          -- viskab vea, kui muster on katki
    RETURN true;
EXCEPTION WHEN others THEN
    RETURN false;
END;
$$;

COMMENT ON FUNCTION wiki_regex_valid(text) IS
    'Kas regulaaravaldis on korrektne? Vigase mustri puhul false, mitte viga.';

-- Muster nagu '.*' või 'a?' sobib tühja stringiga ja 'g' lipuga
-- märgistaks iga positsiooni - kasutu ja aeglane.
CREATE OR REPLACE FUNCTION wiki_regex_empty(pattern text)
RETURNS boolean LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE AS $$
BEGIN
    RETURN '' ~ pattern;
EXCEPTION WHEN others THEN
    RETURN true;                    -- katkine muster on samuti kõlbmatu
END;
$$;

-- --------------------------------------------------------- 2. HTML varjestus

-- NB! '&' peab olema esimene, muidu varjestame enda lisatud olemid uuesti.
CREATE OR REPLACE FUNCTION wiki_html_escape(txt text)
RETURNS text LANGUAGE sql IMMUTABLE PARALLEL SAFE
RETURNS NULL ON NULL INPUT AS $$
    SELECT replace(replace(replace(replace(replace(
        txt, '&', '&amp;'), '<', '&lt;'), '>', '&gt;'),
             '"', '&quot;'), '''', '&#39;');
$$;

-- ------------------------------------------ 3. ühendatud väli: yob+kirjeldus

-- Aasta ja tekst ühes stringis, et üks muster kataks mõlemat:
--   '^192[0-9]\n.*koolimaja'  -> 1920ndate koolimaja-lood
CREATE OR REPLACE FUNCTION wiki_haystack(yob integer, kirjeldus text)
RETURNS text LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
    SELECT COALESCE(NULLIF(yob, 0)::text, '') || E'\n' || COALESCE(kirjeldus, '');
$$;

COMMENT ON FUNCTION wiki_haystack(integer, text) IS
    'yob ja kirjeldus ühe regex-otsingu jaoks kokku liidetud.';

-- ---------------------------------------------------- 4. vastete märgistamine

-- Järjekord on oluline:
--   1) eemalda sisendist sentinel-baidid;
--   2) asenda vasted sentinelitega \x01 ... \x02;
--   3) varjesta KOGU tekst HTML-iks;
--   4) asenda sentinelid <mark> / </mark> vastu.
-- Nii ei saa kasutaja tekst ega muster HTML-i sisse murda (XSS),
-- kuid muster töötab ikkagi algse, varjestamata teksti vastu.
CREATE OR REPLACE FUNCTION wiki_mark(
    txt       text,
    pattern   text,
    flags     text DEFAULT 'gi',
    open_tag  text DEFAULT '<mark>',
    close_tag text DEFAULT '</mark>'
)
RETURNS text LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE AS $$
DECLARE
    sot  constant text := E'\x01';
    eot  constant text := E'\x02';
    body text;
    f    text;
BEGIN
    IF txt IS NULL THEN
        RETURN NULL;
    END IF;

    IF NOT wiki_regex_valid(pattern) OR wiki_regex_empty(pattern) THEN
        RETURN wiki_html_escape(txt);
    END IF;

    -- lubame ainult tuntud lipud; 'g' on märgistamiseks kohustuslik
    f := regexp_replace(COALESCE(flags, 'gi'), '[^gimnpqswx]', '', 'g');
    IF position('g' in f) = 0 THEN
        f := f || 'g';
    END IF;

    body := translate(txt, sot || eot, '');

    BEGIN
        body := regexp_replace(body, '(' || pattern || ')', sot || '\1' || eot, f);
    EXCEPTION WHEN others THEN
        RETURN wiki_html_escape(txt);
    END;

    body := wiki_html_escape(body);
    body := replace(body, sot, open_tag);
    body := replace(body, eot, close_tag);
    RETURN body;
END;
$$;

COMMENT ON FUNCTION wiki_mark(text, text, text, text, text) IS
    'Märgistab regex-vasted <mark> siltidega. Väljund on HTML-varjestatud.';

-- ------------------------------------------ 5. vastete arv (järjestamiseks)

CREATE OR REPLACE FUNCTION wiki_regex_count(txt text, pattern text, flags text DEFAULT 'gi')
RETURNS integer LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE AS $$
DECLARE
    n integer;
    f text;
BEGIN
    IF txt IS NULL OR NOT wiki_regex_valid(pattern) OR wiki_regex_empty(pattern) THEN
        RETURN 0;
    END IF;
    f := regexp_replace(COALESCE(flags, 'gi'), '[^gimnpqswx]', '', 'g');
    IF position('g' in f) = 0 THEN
        f := f || 'g';
    END IF;
    SELECT count(*) INTO n FROM regexp_matches(txt, pattern, f);
    RETURN COALESCE(n, 0);
EXCEPTION WHEN others THEN
    RETURN 0;
END;
$$;

-- --------------------------------------------------- 6. trigrammi-indeksid

-- pg_trgm GIN kiirendab operaatoreid ~ ja ~*, kui mustris on vähemalt
-- üks 3-täheline konstantne osa. Seetõttu peab WHERE-s olema operaator
-- ~* OTSE, mitte plpgsql-mähises.
CREATE INDEX IF NOT EXISTS wiki_artikkel_haystack_ukj_trgm_idx
    ON wiki_artikkel USING gin (
        wiki_haystack(wiki_year(wiki_ukj(hist_date), hist_year), kirjeldus) gin_trgm_ops
    );

CREATE INDEX IF NOT EXISTS wiki_artikkel_haystack_vkj_trgm_idx
    ON wiki_artikkel USING gin (
        wiki_haystack(wiki_year(hist_date, hist_year), kirjeldus) gin_trgm_ops
    );

ANALYZE wiki_artikkel;

-- =====================================================================
--  wiki_headline() - regex-otsingu kontekstiväljavõte märgistatud vastetega
--
--  Miks mitte ts_headline()?
--    ts_headline() töötab tsquery'ga ehk lemmatiseeritud sõnadega ega
--    oska regexi. Meie otsing on POSIX ARE (`^1925\n`, `[jm][õä]gi`,
--    `\y19[0-2][0-9]\y`), seega vajab oma väljavõtjat.
--
--  Leping (sama mis wiki_mark()):
--    * väljund on ALATI HTML-varjestatud; ainsad sildid on open_tag/close_tag;
--    * märgised maha -> varjestatud algteksti alamjada;
--    * vigane või tühja sobiv muster -> väljavõte ilma märgisteta (ei vea);
--    * NULL tekst -> NULL.
-- =====================================================================

CREATE OR REPLACE FUNCTION wiki_headline(
    txt         text,
    pattern     text,
    flags       text    DEFAULT 'gi',
    radius      integer DEFAULT 60,     -- märki vaste ümber
    fragments   integer DEFAULT 3,      -- mitu tükki maksimaalselt
    open_tag    text    DEFAULT '<mark>',
    close_tag   text    DEFAULT '</mark>',
    ellipsis    text    DEFAULT '…'
) RETURNS text AS $$
DECLARE
    -- Sentinelid: baidid, mida tekstis ei esine. Märgistame nendega,
    -- varjestame siis HTML-i ja asendame alles lõpus siltidega - nii ei
    -- saa kasutaja tekstis olev '<mark>' kunagi päris sildiks muutuda.
    SOT  constant text := E'\x01';
    EOT  constant text := E'\x02';
    SNAP constant integer := 25;        -- max märki sõnapiiri otsinguks

    plain   text;
    ws      text;
    marked  text;
    n_len   integer;
    fl      text;

    ms      integer[] := '{}';          -- vastete algused (1-baasil)
    me      integer[] := '{}';          -- vastete lõpud
    flo     integer[] := '{}';          -- fragmentide algused
    fhi     integer[] := '{}';          -- fragmentide lõpud

    i integer; k integer; a integer; b integer; j integer;
    x integer; f integer; lo integer; hi integer; kursor integer;
    tykk text; tulem text := '';
BEGIN
    IF txt IS NULL THEN
        RETURN NULL;
    END IF;

    -- Kasutaja tekstis olevad sentinelid välja, muidu tekiksid valesildid.
    plain  := replace(replace(txt, SOT, ''), EOT, '');
    n_len  := length(plain);
    IF n_len = 0 THEN
        RETURN '';
    END IF;

    radius    := greatest(coalesce(radius, 60), 0);
    fragments := greatest(coalesce(fragments, 3), 1);
    open_tag  := coalesce(open_tag,  '<mark>');
    close_tag := coalesce(close_tag, '</mark>');
    ellipsis  := coalesce(ellipsis,  '…');

    -- Reavahetused tühikuks AINULT sõnapiiri otsimiseks. Pikkus jääb
    -- 1:1, seega ws-i indeksid kehtivad ka plain-i peal.
    ws := regexp_replace(plain, '\s', ' ', 'g');

    ------------------------------------------------------------------
    -- 1. Vastete asukohad
    ------------------------------------------------------------------
    IF wiki_regex_valid(pattern) AND NOT wiki_regex_empty(pattern) THEN
        fl := regexp_replace(coalesce(flags, 'gi'), '[^gips]', '', 'g');
        IF position('g' in fl) = 0 THEN
            fl := fl || 'g';
        END IF;

        marked := regexp_replace(plain, '(' || pattern || ')',
                                 SOT || '\1' || EOT, fl);

        -- Jalutame sentinelite paarid läbi. k hoiab arvet, mitu
        -- sentinelibaiti on enne jooksvat kohta lisatud, et teisendada
        -- marked-indeks tagasi plain-indeksiks.
        i := 1; k := 0;
        LOOP
            a := position(SOT in substr(marked, i));
            EXIT WHEN a = 0;
            a := i + a - 1;
            b := position(EOT in substr(marked, a + 1));
            EXIT WHEN b = 0;
            b := a + b;

            ms := ms || (a - k);
            me := me || (b - k - 2);
            k  := k + 2;
            i  := b + 1;
        END LOOP;
    END IF;

    ------------------------------------------------------------------
    -- 2. Vasteid pole -> teksti algus (nagu ts_headline ShortWord-režiimis)
    ------------------------------------------------------------------
    IF cardinality(ms) = 0 THEN
        hi := least(n_len, 2 * radius);
        IF hi < n_len THEN
            j := position(' ' in substr(ws, hi + 1, SNAP));
            IF j > 0 THEN
                hi := hi + j - 1;
            END IF;
        END IF;
        RETURN wiki_html_escape(substr(plain, 1, hi))
               || CASE WHEN hi < n_len THEN ellipsis ELSE '' END;
    END IF;

    ------------------------------------------------------------------
    -- 3. Fragmendid: aken iga vaste ümber, kattuvad liidetakse
    ------------------------------------------------------------------
    FOR x IN 1 .. cardinality(ms) LOOP
        lo := greatest(1,     ms[x] - radius);
        hi := least(n_len,    me[x] + radius);

        -- Nihuta servad lähima sõnapiirini, et sõnu pooleks ei lõikaks.
        IF lo > 1 THEN
            j := position(' ' in substr(ws, lo, SNAP));
            IF j > 0 THEN lo := lo + j; END IF;
        END IF;
        IF hi < n_len THEN
            j := position(' ' in substr(ws, hi + 1, SNAP));
            IF j > 0 THEN hi := hi + j - 1; END IF;
        END IF;

        -- Sõnapiiri nihe ei tohi vastet ennast ära lõigata.
        lo := least(lo, ms[x]);
        hi := greatest(hi, me[x]);

        IF cardinality(flo) > 0 AND lo <= fhi[cardinality(fhi)] + 1 THEN
            fhi[cardinality(fhi)] := greatest(fhi[cardinality(fhi)], hi);
        ELSIF cardinality(flo) < fragments THEN
            flo := flo || lo;
            fhi := fhi || hi;
        ELSE
            EXIT;                        -- limiit täis, ülejäänud vasted ära
        END IF;
    END LOOP;

    ------------------------------------------------------------------
    -- 4. Koosta väljund: varjesta tükkhaaval, märgised peale
    ------------------------------------------------------------------
    FOR f IN 1 .. cardinality(flo) LOOP
        tykk := '';
        kursor := flo[f];
        FOR x IN 1 .. cardinality(ms) LOOP
            IF ms[x] >= flo[f] AND me[x] <= fhi[f] THEN
                tykk := tykk
                     || wiki_html_escape(substr(plain, kursor, ms[x] - kursor))
                     || open_tag
                     || wiki_html_escape(substr(plain, ms[x], me[x] - ms[x] + 1))
                     || close_tag;
                kursor := me[x] + 1;
            END IF;
        END LOOP;
        tykk := tykk || wiki_html_escape(substr(plain, kursor, fhi[f] - kursor + 1));

        tulem := tulem || CASE WHEN f > 1 THEN ellipsis ELSE '' END || tykk;
    END LOOP;

    IF flo[1] > 1 THEN
        tulem := ellipsis || tulem;
    END IF;
    IF fhi[cardinality(fhi)] < n_len THEN
        tulem := tulem || ellipsis;
    END IF;

    RETURN tulem;
END;
$$ LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE;

COMMENT ON FUNCTION wiki_headline(text, text, text, integer, integer, text, text, text)
    IS 'Regex-otsingu kontekstiväljavõte. Väljund on alati HTML-varjestatud; '
       'vigane muster annab märgisteta väljavõtte, mitte vea.';


-- =====================================================================
--  wiki_headline_rank() - lihtne asjakohasuse hinne järjestamiseks
--
--  Mitte ts_rank() asendus, vaid odav heuristika:
--    vastete arv + boonus, kui esimene vaste on teksti alguses.
-- =====================================================================

CREATE OR REPLACE FUNCTION wiki_headline_rank(
    txt     text,
    pattern text,
    flags   text DEFAULT 'gi'
) RETURNS double precision AS $$
DECLARE
    arv integer;
    esimene integer;
BEGIN
    arv := wiki_regex_count(txt, pattern, flags);
    IF arv = 0 THEN
        RETURN 0;
    END IF;
    -- Mida varem esimene vaste, seda kõrgem hinne (0..1 lisapunkti).
    esimene := coalesce(nullif(position(
        substring(txt from pattern) in txt), 0), 1);
    RETURN arv + 1.0 / (1.0 + esimene::double precision / 100.0);
END;
$$ LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE;
