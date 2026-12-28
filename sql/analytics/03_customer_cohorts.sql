-- Customer cohorts: share of each first-order-month cohort that orders again 1, 2 and 3 months later
WITH customer_months AS (
    SELECT DISTINCT c.customer_id, d.year * 12 + (d.month - 1) AS month_idx
    FROM fact_sales f
    JOIN dim_customer c ON c.customer_key = f.customer_key   -- any version: cohorts follow the person
    JOIN dim_date d     ON d.date_key = f.date_key
),
first_month AS (
    SELECT customer_id, MIN(month_idx) AS cohort_idx FROM customer_months GROUP BY customer_id
),
activity AS (
    SELECT fm.cohort_idx, cm.month_idx - fm.cohort_idx AS months_since, COUNT(*) AS active
    FROM customer_months cm
    JOIN first_month fm USING (customer_id)
    GROUP BY fm.cohort_idx, months_since
)
SELECT
    printf('%04d-%02d', cohort_idx / 12, cohort_idx % 12 + 1)                                  AS cohort,
    MAX(CASE WHEN months_since = 0 THEN active END)                                            AS customers,
    ROUND(100.0 * MAX(CASE WHEN months_since = 1 THEN active END)
          / MAX(CASE WHEN months_since = 0 THEN active END), 1)                                AS month_1_pct,
    ROUND(100.0 * MAX(CASE WHEN months_since = 2 THEN active END)
          / MAX(CASE WHEN months_since = 0 THEN active END), 1)                                AS month_2_pct,
    ROUND(100.0 * MAX(CASE WHEN months_since = 3 THEN active END)
          / MAX(CASE WHEN months_since = 0 THEN active END), 1)                                AS month_3_pct
FROM activity
GROUP BY cohort_idx
ORDER BY cohort_idx;
