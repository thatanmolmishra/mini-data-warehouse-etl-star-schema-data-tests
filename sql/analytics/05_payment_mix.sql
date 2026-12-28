-- Payment mix by Indian fiscal quarter: share of orders paid by each method
WITH orders AS (
    SELECT DISTINCT f.order_id, f.payment_method, d.fiscal_year || ' Q' || d.fiscal_quarter AS fiscal_quarter
    FROM fact_sales f
    JOIN dim_date d ON d.date_key = f.date_key
)
SELECT
    fiscal_quarter,
    COUNT(*)                                                                         AS orders,
    ROUND(100.0 * SUM(payment_method = 'UPI') / COUNT(*), 1)                         AS upi_pct,
    ROUND(100.0 * SUM(payment_method = 'Card') / COUNT(*), 1)                        AS card_pct,
    ROUND(100.0 * SUM(payment_method = 'Cash on Delivery') / COUNT(*), 1)            AS cod_pct,
    ROUND(100.0 * SUM(payment_method IN ('Wallet', 'Net Banking')) / COUNT(*), 1)    AS wallet_netbanking_pct
FROM orders
GROUP BY fiscal_quarter
ORDER BY fiscal_quarter;
