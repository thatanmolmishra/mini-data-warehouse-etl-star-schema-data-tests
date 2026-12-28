-- Revenue by customer city: city at the time of the order (SCD2) vs today's city (what a Type 1 dimension would show)
WITH sales AS (
    SELECT f.net_amount, hist.city AS city_at_order, cur.city AS current_city
    FROM fact_sales f
    JOIN dim_customer hist ON hist.customer_key = f.customer_key
    JOIN dim_customer cur  ON cur.customer_id = hist.customer_id AND cur.is_current = 1
),
long AS (
    SELECT city_at_order AS city, net_amount AS at_order, 0 AS at_current FROM sales
    UNION ALL
    SELECT current_city, 0, net_amount FROM sales
)
SELECT
    city,
    ROUND(SUM(at_order), 0)                      AS revenue_city_at_order_inr,
    ROUND(SUM(at_current), 0)                    AS revenue_current_city_inr,
    ROUND(SUM(at_current) - SUM(at_order), 0)    AS misattributed_by_type1_inr
FROM long
GROUP BY city
ORDER BY revenue_city_at_order_inr DESC;
