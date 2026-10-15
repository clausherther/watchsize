-- Every model is fetched now, not just men's: pages the old men's pre-filter skipped before
-- fetching (women's collections, Omega sizes under 36 mm) go back in the queue. is_mens is
-- still worked out after fetching (brand label, womens_families, size).
SET search_path = watchsize;

UPDATE variant SET status = 'new', skip_reason = NULL
WHERE status = 'skipped' AND coalesce(skip_reason, '') <> 'robots.txt';
