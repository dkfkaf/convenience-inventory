-- 기존 스키마를 선택한 상태에서 실행합니다. 적용한 단계는 재실행 시 건너뜁니다.
SET @inventory_001_fk_checks = @@SESSION.foreign_key_checks;
SET SESSION foreign_key_checks = 1;

SELECT m.id AS movement_id, m.waste_id, m.lot_id AS movement_lot_id, w.lot_id AS waste_lot_id
FROM inventory_movements AS m
LEFT JOIN waste_records AS w ON w.id = m.waste_id
WHERE m.waste_id IS NOT NULL AND (w.id IS NULL OR m.lot_id <> w.lot_id)
ORDER BY m.id;

SET @inventory_001_sql = IF(EXISTS (
    SELECT 1 FROM information_schema.statistics
    WHERE table_schema = DATABASE() AND table_name = 'waste_records'
      AND index_name = 'uq_waste_records_id_lot'
), 'DO 0', 'ALTER TABLE waste_records ADD UNIQUE KEY uq_waste_records_id_lot (id, lot_id)');
PREPARE inventory_001_statement FROM @inventory_001_sql;
EXECUTE inventory_001_statement;
DEALLOCATE PREPARE inventory_001_statement;

-- 기존 행을 검증한 뒤 새 제약을 추가합니다. 불일치가 있으면 여기서 실패합니다.
SET @inventory_001_sql = IF(EXISTS (
    SELECT 1 FROM information_schema.referential_constraints
    WHERE constraint_schema = DATABASE() AND table_name = 'inventory_movements'
      AND constraint_name = 'fk_inventory_movements_waste_lot'
), 'DO 0', 'ALTER TABLE inventory_movements ADD CONSTRAINT fk_inventory_movements_waste_lot FOREIGN KEY (waste_id, lot_id) REFERENCES waste_records (id, lot_id)');
PREPARE inventory_001_statement FROM @inventory_001_sql;
EXECUTE inventory_001_statement;
DEALLOCATE PREPARE inventory_001_statement;

-- 복합 외래 키가 적용된 뒤 기존 단일 외래 키를 정리합니다.
SET @inventory_001_sql = IF(EXISTS (
    SELECT 1 FROM information_schema.referential_constraints
    WHERE constraint_schema = DATABASE() AND table_name = 'inventory_movements'
      AND constraint_name = 'fk_inventory_movements_waste'
) AND EXISTS (
    SELECT 1 FROM information_schema.referential_constraints
    WHERE constraint_schema = DATABASE() AND table_name = 'inventory_movements'
      AND constraint_name = 'fk_inventory_movements_waste_lot'
), 'ALTER TABLE inventory_movements DROP FOREIGN KEY fk_inventory_movements_waste', 'DO 0');
PREPARE inventory_001_statement FROM @inventory_001_sql;
EXECUTE inventory_001_statement;
DEALLOCATE PREPARE inventory_001_statement;

SET @inventory_001_sql = IF(EXISTS (
    SELECT 1 FROM information_schema.statistics
    WHERE table_schema = DATABASE() AND table_name = 'sales'
      AND index_name = 'ix_sales_date_product_quantity'
), 'DO 0', 'ALTER TABLE sales ADD INDEX ix_sales_date_product_quantity (sold_on, product_id, quantity)');
PREPARE inventory_001_statement FROM @inventory_001_sql;
EXECUTE inventory_001_statement;
DEALLOCATE PREPARE inventory_001_statement;

SET SESSION foreign_key_checks = @inventory_001_fk_checks;
