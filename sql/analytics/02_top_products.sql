-- Top 10 products by net revenue, with share of total revenue
SELECT
    RANK() OVER (ORDER BY SUM(f.net_amount) DESC)                           AS rank,
    p.product_id,
    p.product_name,
    p.category,
    SUM(f.quantity)                                                         AS units,
    ROUND(SUM(f.net_amount), 0)                                             AS net_revenue_inr,
    ROUND(100.0 * SUM(f.net_amount) / SUM(SUM(f.net_amount)) OVER (), 2)    AS revenue_share_pct
FROM fact_sales f
JOIN dim_product p ON p.product_key = f.product_key
GROUP BY p.product_key
ORDER BY net_revenue_inr DESC
LIMIT 10;
