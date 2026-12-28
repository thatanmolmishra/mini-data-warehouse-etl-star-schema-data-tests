-- Monthly revenue: orders, units, net revenue and average order value
SELECT
    d.year_month                                                  AS month,
    COUNT(DISTINCT f.order_id)                                    AS orders,
    SUM(f.quantity)                                               AS units,
    ROUND(SUM(f.net_amount), 0)                                   AS net_revenue_inr,
    ROUND(SUM(f.net_amount) / COUNT(DISTINCT f.order_id), 0)      AS avg_order_value_inr,
    ROUND(100.0 * SUM(f.discount_amount) / SUM(f.gross_amount), 1) AS discount_share_pct
FROM fact_sales f
JOIN dim_date d ON d.date_key = f.date_key
GROUP BY d.year_month
ORDER BY month;
