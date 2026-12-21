# Backend requirements for the complete Figma V3.1 (not implemented)

Every item is read-only data except B12. Until an item exists the dashboard shows a dash or an explained empty state, never an estimate.

| Id | Data | Used by |
|---|---|---|
| B1 | Disponueshmëria e burimeve për orë, 24 h (361, 870, Binance) | Overview |
| B1b | Veprimet e kryera të operatorit (7 ditë) dhe hapur/mbyllur në ditë | Operator Actions |
| B2 | Seria e moshës së çmimit të 361 (60 min) | System |
| B3 | Shpenzimi AI për ofrues në ditë; shpenzimi i kërkimit në muaj; shpenzim dhe versione në listën e fushatave | AI, Research |
| B4 | Refuzimet Scalping sipas orës UTC (5 ditë) dhe koha e fundit për arsye | Scalping › Analytics |
| B5 | Shpërndarja e vonesës së tick-eve dhe seritë p50/p95 (60 min) | Scalping, System |
| B6 | CPU dhe memoria e host-it (vlera dhe histori 6 h) | System |
| B7 | Gjendja e testit të rikthimit të backup-it | System |
| B8 | Native acceptance për version | Research, Overview |
| B9 | Imazhi i gateway-t dhe rregullimi i orës për terminal | System |
| B10 | Imazhet api / worker / sandbox në identitetin e release-it | System |
| B11 | Drawdown në %, sa porta kaluan (n/6), etiketa e skenarit për çdo provë, familja e fushatës | Strategies, Research |
| B12 | Rinisja e terminalit kryesor nga dashboard-i (veprim i ri, kërkon vendim të veçantë) | Settings |
| B13 | Numri dhe çelësi i protokollit që po punon, veç nga ai i ofruar | Scalping |
