-- 현재 잔량과 입고·판매·폐기 증감 합계가 다른 로트만 조회합니다.
SELECT l.id AS lot_id,
       l.product_id,
       l.remaining_quantity,
       COALESCE(SUM(m.quantity_delta), 0) AS movement_quantity
FROM stock_lots AS l
LEFT JOIN inventory_movements AS m ON m.lot_id = l.id
GROUP BY l.id, l.product_id, l.remaining_quantity
HAVING l.remaining_quantity <> movement_quantity
ORDER BY l.id;
