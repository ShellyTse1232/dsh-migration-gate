# 案例验收表

由 ```python tools/run_cases.py``` 生成，不要手改。

| 案例 | 预期 | 实际 | 逐环节 | 结论 |
| --- | --- | --- | --- | --- |
| 案例 A：型号错配拦截 | FAIL | FAIL | 型号一致性=FAIL；时钟与 CAN 位时序=跳过；固件体积=跳过 | 一致 |
| 案例 B：换主控后的时钟、CAN 位时序与体积全链路 | PASS | PASS | 型号一致性=PASS；时钟与 CAN 位时序=PASS；固件体积=PASS | 一致 |
| 案例 C：固件体积超限拦截 | FAIL | FAIL | 型号一致性=PENDING；时钟与 CAN 位时序=PENDING；固件体积=FAIL | 一致 |
| 案例 D：固件放得下（体积判据的通过路径） | PENDING | PENDING | 型号一致性=PENDING；时钟与 CAN 位时序=PENDING；固件体积=PASS | 一致 |
| 案例 E：真实工程作为旧硬件（立创 EDA 网表） | PENDING | PENDING | 型号一致性=PENDING；时钟与 CAN 位时序=PASS；固件体积=PENDING | 一致 |
