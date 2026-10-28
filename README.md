# StockAnalyzer

一個基於 Shioaji API 的臺灣股票分析工具，提供基本面篩選、技術指標分析、多策略買賣訊號及交易摘要。

## 功能特性

- 🔓 自動登入 Shioaji API
- 📊 批量更新股票 K 線數據
- 📈 計算 RSI（相對強弱指標）
- 🎯 可調整 RSI、MA 及各 Tracker 的策略參數
- ✅ 可選擇啟用 Drawdown Refill、Bottom Rebound、Top Pullback
- 📉 匯出買賣訊號圖表及交易摘要
- 📝 結構化日誌記錄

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
4. 安裝依賴：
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

「下載、計算與分析」等可捲動頁面可將滑鼠移到內容區域（包含輸入欄位或按鈕上）後使用滾輪上下瀏覽。

```bash
python main.py
```

三個按鈕會在目前工作資料夾分別產生 `{日期}_stock_data.xlsx`、`{日期}_calculate_report.xlsx` 和 `{日期}_analyze_result.xlsx`；分析結果另包含有訊號股票的 HTML 圖表報告。計算需先完成下載，分析需先完成下載及計算。

股票資料下載需要有效的 Shioaji API 憑證。GUI 可選取 API YAML 檔案及憑證區段名稱（預設為 `SecondKey`，可依 YAML 內容調整）。

下單頁預設使用 Shioaji 模擬模式。正式模式需提供 CA 憑證檔、憑證密碼及身分證字號；CA 密碼僅在本次登入期間使用，不會寫入設定檔。登入後須選擇證券帳戶，每筆委託均需確認；整股數量以張為單位，盤中零股以股為單位。請在送出前再次核對模式、帳戶、價格及數量。

### 執行測試

安裝依賴並執行 pytest：
```bash
pip install -r requirements.txt
python -m pytest
```

### 程式流程

1. **登入與下載** - 使用 API 認證登入 Shioaji，下載分析所需的歷史資料
2. **計算指標** - 依照 GUI 輸入的週期計算 RSI、MA、BIAS、量能及漲勢資料
3. **執行策略** - 僅評估本次勾選的 Tracker，並套用各策略參數
4. **產生報表** - 輸出 Excel 分析結果、訊號歷史圖表及交易摘要

## 專案結構

```
StockAnalyzer/
├── main.py                 # 工作流程組裝與 GUI 啟動入口
├── logging_config.json     # 日誌設定
├── requirements.txt        # 執行與測試依賴
├── tests/                  # 單元與流程回歸測試
└── src/
    ├── api.py              # 憑證載入與 Shioaji 生命週期
    ├── data_processor.py   # CSV、日期及股票清單工具
    ├── gui.py              # Tkinter 介面與輸入驗證
    ├── models.py           # 設定與資料模型
    ├── parser.py           # RSI、MA、BIAS、量能與漲勢分析
    ├── report_generator.py # Excel 報表建構
    ├── retriever.py        # K 線下載與價格快取
    └── tracker.py          # 買賣策略與投票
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
- 歷史收盤價會以首次取得的值保存在 `.stock_close_cache.sqlite3`，避免 API 回補或修訂歷史 K 線時改變既有分析結果；首次建立快取時會先匯入目錄中既有的 `*_stock_data.xlsx` 報表。刪除此快取會重新建立價格基準。

## 依賴套件

- shioaji - 臺灣股票 API
- pyyaml - YAML 配置檔案解析
- tqdm - 進度條顯示
- pandas - 資料分析（如適用）

## 常見問題

**Q: 為什麼看到亂碼？**
A: 確保檔案編碼設定為 UTF-8，並檢查 `logging_config.json` 中的 encoding 設定。

**Q: 如何調整指標與策略參數？**
A: 在 GUI 的「完整分析流程」分頁修改參數；預設值會從 `AnalysisConfig` 讀取。策略勾選框可控制本次分析啟用哪些 Tracker。

## 授權

本專案僅供學習和研究使用。