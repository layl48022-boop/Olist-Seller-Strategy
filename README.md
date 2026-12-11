# Olist 电商经营诊断与商家运营策略

基于巴西 Olist 公开订单，诊断平台增长和经营异常，识别需要优先关注的商家与履约环节，并比较有限运营名额下的商家排序规则。

## 核心发现

- **订单扩张贡献了主要增量。** 2017 年 2 月至 2018 年 7 月，首尾月商品 GMV 净增 63.37 万 BRL。2018 年 6 月 GMV 环比下降 12.43%，两月均有成交的 799 家商家贡献了约 12.05 万 BRL 的降幅。
- **跨州履约先排查交运后。** 具有完整履约时间记录的单商家订单中，跨州比州内平均多用 7.43 天，其中 7.30 天发生在交运后。
- **高价值商家按不同风险治理。** 2018-05-01 时点，144 家高价值高风险商家贡献近 90 日可验证 GMV 的 41.73%。
- **名额不同，排序取舍不同。** 在 2018 年 6 月的历史验证中，按历史迟交订单数分配 30 个名额，覆盖 107/274 笔候选商家的未来迟交订单。覆盖结果为离线观察，实际干预效果仍需验证。

## Power BI 看板

[平台经营概览](docs/assets/dashboards/platform.png) · [商家运营分析](docs/assets/dashboards/sellers.png) · [履约风险分析](docs/assets/dashboards/fulfillment.png) · [模型与 DAX](docs/power-bi.md)

[![Power BI 平台经营概览原生画面](docs/assets/dashboards/platform.png)](docs/assets/dashboards/platform.png)

## 报告和复现

- [在线作品集](https://layl48022-boop.github.io/Olist-Seller-Strategy/) · [HTML 业务报告](docs/index.html) · [复现说明](docs/reproduction.md) · [数据来源和许可](docs/data-source.md)
- 报告使用 HTML、CSS 和静态图表，打开 `docs/index.html` 即可浏览。
- MySQL 和 SQL 用于清洗和聚合订单数据。Python 用于经营拆解、商家分层、历史排序和制图。Power BI Desktop 与 DAX 用于本地交互报表。报表文件和逐商家数据为本地材料。
