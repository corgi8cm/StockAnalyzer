# StockAnalyzer

一個基於 Shioaji API 的臺灣股票分析工具，提供基本面篩選、技術指標分析、多策略買賣訊號及交易摘要。

## 功能特性

- 🔓 自動登入 Shioaji API
- 📊 批量下載日 K（OHLCV）數據
- 📈 計算 RSI（相對強弱指標）
- 🎯 可調整 RSI、MA 及各 Tracker 的策略參數
- ✅ 可選擇啟用 Drawdown Refill、Bottom Rebound、Top Pullback、MACD Short Swing、Volume & Chip Oscillation
- 📉 匯出買賣訊號圖表及交易摘要
- 📝 結構化日誌記錄與下單稽核紀錄

## 系統要求

- Python 3.10+
- 有效的 Shioaji API 認證

## 安裝步驟

1. 克隆或下載本專案
2. 建立虛擬環境：
   ```bash
   python -m venv venv
   ```
3. 啟動虛擬環境：
   - Windows: `venv\Scripts\activate`
   - macOS/Linux: `source venv/bin/activate`
4. 安裝依賴（版本已鎖定）：
   ```bash
   pip install -r requirements.txt
   ```

## 設定

1. 在專案根目錄建立 `api_key.yaml`：
   ```yaml
   ThirdKey:
     api_key: "your_api_key"
     secret_key: "your_secret_key"
   ```

2. 修改 `logging_config.json` 中的日誌設定（預設使用 UTF-8 編碼）

## 使用方法

本程式透過桌面 GUI 操作。直接執行主程式會開啟 GUI，版本資訊顯示於視窗標題區。「基本面報表與股票清單」可選取三份財報並指定輸出位置；「下載、計算與分析」頁籤提供三個獨立按鈕，可依序下載股票資料、計算技術指標，再產生分析報表及選擇要啟用的 Tracker。「買賣紀錄查詢」會載入分析結果活頁簿，依股票分組，只整理各股票最新一段連續的 BUY 或 SELL 訊號；可按「最近連續買入訊號」或「最近連續賣出訊號」切換顯示，避免兩區同時佔用畫面。每筆訊號包含訊號日期、當日收盤價及相對最新有效收盤價的變化百分比；變化為正數顯示紅色，負數顯示綠色。載入完成後，可按「輸出整理結果」將這些訊號分別匯出至 Excel 工作表。「下單建議」可載入分析結果並登入 Shioaji，買入建議價取連續買入訊號收盤價最低值，賣出建議價取連續賣出訊號收盤價最高值；每筆限價 ROD 委託需逐筆確認，並可選整股張數或盤中零股股數：

MACD 的快線、慢線與訊號線 EMA 週期，以及 MACD 計算回溯天數，可在「下載、計算與分析」頁籤的「顯示策略參數」中調整；預設值為 5、13、4 與 60 日。計算回溯天數控制 MACD EMA 所使用的近期 K 線範圍，分析輸出日期仍由「技術指標回溯天數」控制；若 K 線回溯天數少於 MACD 計算回溯天數，系統會記錄警告並使用所有可用 K 線。若「技術指標回溯天數」大於 MACD 計算回溯天數，系統會記錄警告並自動把 EMA 計算範圍延長到涵蓋所有輸出日期；此時最早幾週的 MACD 缺少暖身期，若需要較穩定的數值，可把 MACD 計算回溯天數設為技術指標回溯天數再加約 30 日（需有足夠的 K 線）。計算時使用這些設定產生 DIF、Signal 與 Histogram=(DIF−Signal)×2，並分別寫入計算報表。MACD Short Swing Tracker 預設要求 DIF/Signal 的交叉狀態連續維持 3 個交易日才確認，並在每次訊號後預設冷卻 3 個交易日，冷卻期間不累積相反方向交叉的確認天數；確認天數及反向冷卻天數都可在策略參數中調整。相同方向不會重複發訊號，直到相反方向訊號出現。確認後的 DIF 上穿 Signal 且 DIF ≤ 0，或 DIF 絕對值 ≤ 0.5／小於收盤價 1% 時買入；確認後的 DIF 下穿 Signal、柱狀體連續兩日縮減並轉負，或持有滿 20 個交易日時賣出。啟用 MACD Tracker 時，其持倉退出賣出訊號優先於一般策略投票，以免其他策略的買入票延遲離場。MACD Tracker 可在分析策略中單獨啟用或停用。

「Bottom Rebound」以長期 RSI 判斷是否位於低檔（一般 ≤ 30、VIP ≤ 40），並要求 BIAS 與收盤價較前一日上升，且**短期 RSI** 較前一日的變化大於「短期 RSI 變化下限」（預設 −10）。

「Volume & Chip Oscillation」策略使用下載的 OHLCV 資料，預設以總分至少 3 分作為買進門檻（滿分 5 分）：成交量高於包含當日的 20 日均量 1.5 倍得 2 分，高於 1.3 倍得 1 分；收盤達 10 日新低得 2 分，或為 13 日區間次低得 1 分；收紅 K 或有有效下影線得 1 分。各條件權重、放量倍數、低點回溯區間及買進門檻均可在策略參數中調整；新低與次低以收盤價排序判定，兩個區間都包含當日。此策略依設定只產生買進訊號，不自行產生賣出訊號；它使用價量資料，不代表直接計算法人籌碼流向。

「下載、計算與分析」等可捲動頁面可將滑鼠移到內容區域（包含輸入欄位或按鈕上）後使用滾輪上下瀏覽。

```bash
python main.py
```

三個按鈕會在目前工作資料夾分別產生 `{日期}_stock_data.xlsx`、`{日期}_calculate_report.xlsx` 和 `{日期}_analyze_result.xlsx`；分析結果另包含有訊號股票的 HTML 圖表報告。計算需先完成下載，分析需先完成下載及計算。「K 線回溯天數」預設為 365 個工作日（約一年半的交易資料）。

視窗上方的「前一交易日美股」會在開啟時自動載入 S&P 500、那斯達克、道瓊工業、費城半導體與台積電 ADR 在前一個美股交易日的收盤與漲跌幅（上漲紅色、下跌綠色），可按「重新整理」更新。資料來自 Yahoo Finance 公開日線資料，不需 API 金鑰；對台股日期 T，取美東日期早於 T 且已收盤的最後一個美股交易日（例如台股週一對應美股上週五，美股盤中尚未收盤的交易日不計入）。分析時也會依「資料日期」把同樣的資訊放在 HTML 圖表報告最上方，並在每個買賣點的滑鼠提示與訊號明細表的「前一交易日美股」欄，顯示該訊號日的前一個美股交易日各指數漲跌幅（整段分析期間只抓取一次美股資料）；無法連線時只會記錄警告並註明無法取得，不影響分析。

HTML 圖表報告（`{日期}_signal_charts.html`）中，滑鼠移到買賣點可看到觸發該訊號的策略，圖表下方另列出訊號明細與交易績效：
- 只做多：SELL 之前的每個 BUY 都以當日收盤價買進相同股數，進場價為這些 BUY 收盤價的平均；第一個 SELL 以當日收盤價全數出場，空手時的 SELL 忽略。尚未出場的部位以所有 BUY 的平均價對比最新收盤價計算未實現報酬。
- 毛報酬 = 出場價 ÷ 平均進場價 − 1；淨報酬另扣除買賣手續費各 0.1425%（未計折扣與最低手續費）及賣出證交稅（股票 0.3%、代號 00 開頭的 ETF 0.1%）。平倉的 SELL 標記會直接顯示淨報酬。
- 每檔股票顯示交易筆數、已平倉勝率（以淨報酬判斷）與逐筆複利的累計淨報酬；報告最上方的「整體績效」彙總所有股票的交易筆數、勝率與平均每筆淨報酬。
- 以訊號當日收盤價成交為理想情境，實際成交價可能不同；報酬未考慮資金配置。

股票資料下載需要有效的 Shioaji API 憑證。GUI 可選取 API YAML 檔案及憑證區段名稱（預設為 `SecondKey`，可依 YAML 內容調整）。

下載時優先使用 Shioaji `daily_quotes`：每個交易日一次請求即可取得所有股票的日 OHLCV。若 `daily_quotes` 回傳的交易日不到要求天數的一半（例如 API 無法提供較舊日期），會自動改為逐檔下載 1 分 K 並彙整為日 K（開盤取第一根、最高／最低取極值、收盤取最後一根、成交量加總）。股票清單中的代號會自動補回前導零（Excel 常把 `0050` 存成 `50`）。

下單頁預設使用 Shioaji 模擬模式。正式模式需提供 CA 憑證檔、憑證密碼及身分證字號；CA 密碼僅在本次登入期間使用，不會寫入設定檔。登入後須選擇證券帳戶，每筆委託均需確認；整股數量以張為單位，盤中零股以股為單位。委託價若超出商品合約當日漲跌停範圍會被拒絕、不會送出。每筆委託嘗試與結果（rejected／requested／submitted／failed）都會附加記錄到專案根目錄的 `order_audit.jsonl`；若無法寫入稽核紀錄，委託不會送出。請在送出前再次核對模式、帳戶、價格及數量。

### 開發與測試

安裝開發依賴後，執行 lint、型別檢查與測試；只想跑測試時 `python -m pytest` 不需要額外套件。加上 `--cov` 會檢查覆蓋率門檻（90%，`src/gui.py` 的 Tkinter 視窗程式不計入）：
```bash
pip install -r requirements-dev.txt
python -m ruff check .
python -m mypy
python -m pytest --cov=src --cov=main
```
GitHub Actions（`.github/workflows/ci.yml`）會在 push 與 pull request 時於 Windows、Python 3.10／3.13 執行相同檢查。

### 程式流程

1. **登入與下載** - 使用 API 認證登入 Shioaji，下載分析所需的歷史資料
2. **計算指標** - 依照 GUI 輸入的週期計算 RSI、MA、BIAS、量能及漲勢資料
3. **執行策略** - 僅評估本次勾選的 Tracker，並套用各策略參數
4. **產生報表** - 輸出 Excel 分析結果、訊號歷史圖表及交易摘要

## 專案結構

```
StockAnalyzer/
├── main.py                 # 日誌設定與 GUI 啟動入口
├── logging_config.json     # 日誌設定
├── pyproject.toml          # pytest、coverage、ruff、mypy 設定
├── requirements.txt        # 執行依賴（鎖定版本）
├── requirements-dev.txt    # 開發／測試依賴
├── tests/                  # 單元與流程回歸測試
└── src/
    ├── analysis.py         # 逐股策略評估與分析結果報表
    ├── api.py              # 憑證載入與 Shioaji 生命週期
    ├── data_processor.py   # CSV、日期、股票代號及股票清單工具
    ├── gui.py              # Tkinter 視窗
    ├── gui_forms.py        # GUI 表單欄位定義與輸入驗證
    ├── models.py           # 設定與資料模型
    ├── parser.py           # RSI、MA、BIAS、MACD、量能與漲勢（向量化計算）
    ├── report_generator.py # Excel 報表建構
    ├── retriever.py        # 日 K 下載與價格快取
    ├── signal_report.py    # 訊號整理、交易摘要與 HTML 圖表
    ├── tracker.py          # 買賣策略與投票
    ├── us_market.py        # 前一交易日美股指數（Yahoo Finance）
    ├── trading.py          # 下單建議、漲跌停檢查與稽核紀錄
    └── workflow.py         # 下載／計算／分析流程與 GUI handler
```

## 輸出日誌

程式會將分析結果寫入 `main.log`，格式為：
```
2026-05-18 22:00:00 INFO: {股票名稱}: {股票代碼} has potential golden cross with short-term RSI {值} and long-term RSI {值}
```

## 異常處理

- **401 Token Expired** - API token 已過期，需要重新登入
- **503 Service Unavailable** - API 服務暫時不可用

詳見 `shioaji.log` 的完整異常日誌。

## 注意事項

- 首次執行可能需要較長時間下載歷史 K 線數據
- 建議在市場交易時間外執行此程式
- API 回應中的中文訊息使用 UTF-8 編碼
- `api_key.yaml` 包含敏感資訊，請勿提交到版本控制
- 歷史收盤價會以首次取得的值保存在 `.stock_close_cache.sqlite3`，避免 API 回補或修訂歷史 K 線時改變既有分析結果；首次建立快取時會先匯入目錄中既有的 `*_stock_data.xlsx` 報表。當日收盤價要到 14:30 之後才會寫入快取，避免盤中執行時把盤中價格當成收盤價。刪除此快取會重新建立價格基準。

## 依賴套件

- shioaji - 臺灣股票 API
- pyyaml - YAML 配置檔案解析
- tqdm - 進度條顯示
- pandas、numpy - 資料分析與指標計算
- openpyxl - Excel 讀寫
- requests - 股票清單下載

## 常見問題

**Q: 為什麼看到亂碼？**
A: 確保檔案編碼設定為 UTF-8，並檢查 `logging_config.json` 中的 encoding 設定。

**Q: 如何調整指標與策略參數？**
A: 在 GUI 的「完整分析流程」分頁修改參數；預設值會從 `AnalysisConfig` 讀取。策略勾選框可控制本次分析啟用哪些 Tracker。

## 授權

本專案僅供學習和研究使用。