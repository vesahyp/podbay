-- The visit funnel, one row per day, site and step: the sessions that
-- took this step and every step before it in the same session, so each
-- step is at most the one before (the steps nest). Humans only.
--
-- The path to an install: reach the install section, copy the commands.
--
-- The columns (day, site, step_idx, step, sessions) are the same in every
-- site workspace, so the jeeves sites workspace stacks them.
WITH s AS (
  SELECT day, site, sid,
         MAX(CASE WHEN q['sel'] IN ('section-install', 'install-copy', 'install-readme') THEN 1 ELSE 0 END) AS install,
         MAX(CASE WHEN e = 'click' AND q['sel'] = 'install-copy' THEN 1 ELSE 0 END) AS copied
  FROM ev
  WHERE NOT is_bot AND sid IS NOT NULL
  GROUP BY day, site, sid
)
SELECT day, site, 1 AS step_idx, 'Sessions' AS step, COUNT(*) AS sessions
FROM s GROUP BY day, site
UNION ALL
SELECT day, site, 2, 'Reached the install section', SUM(install)
FROM s GROUP BY day, site
UNION ALL
SELECT day, site, 3, 'Copied the install commands', SUM(install * copied)
FROM s GROUP BY day, site
