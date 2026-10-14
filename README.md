# StockAnalyzer

一個基於 Shioaji API 的臺灣股票分析工具，通過 RSI 技術指標識別潛在的黃金交叉買進訊號。

## 功能特性

- 🔓 自動登入 Shioaji API
- 📊 批量更新股票 K 線數據
- 📈 計算 RSI（相對強弱指標）
- 🎯 識別黃金交叉信號
- 📝 結構化日誌記錄

## 系統要求

- Python 3.8+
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

本程式透過桌面 GUI 操作，不再提供命令列子指令。直接執行主程式會開啟 GUI，版本資訊顯示於視窗標題區。「基本面報表與股票清單」可一次選取三份財報，產生完整基本面報表及依條件篩選後的股票清單，並可指定最多保留的檔數與兩份輸出檔案；「完整分析流程」頁面會說明計算指標、參數及買賣條件，執行紀錄會逐步顯示下載、計算項目與實際使用參數。買入條件包含回撤至前次買入價 90% 以下或底部反彈訊號；賣出條件為長期 RSI 至少 70 且 BIAS 下降，VIP 清單會放寬底部反彈 RSI 門檻。「買賣紀錄查詢」可載入分析結果活頁簿，左側買入紀錄與右側賣出紀錄分別以每支股票一個表格顯示最新一段連續訊號（忽略無訊號日期）及各訊號日期的收盤價；沒有買賣訊號的股票不會顯示：
```bash
python main.py
```

完整流程會在目前工作資料夾依序產生 `{日期}_stock_data.xlsx`、`{日期}_calculate_report.xlsx` 和 `{日期}_analyze_result.xlsx`。若中途失敗，後續步驟不會繼續執行。

股票資料下載需要有效的 Shioaji API 憑證。GUI 可選取 API YAML 檔案及憑證區段名稱（預設為 `SecondKey`，可依 YAML 內容調整）。

### 執行測試

安裝開發依賴並執行 pytest：
```bash
pip install -r requirements-dev.txt
python -m pytest
```

### 程式流程

1. **登入** - 使用 API 認證登入 Shioaji
2. **取得股票代碼** - 從臺灣證交所網站抓取上市股票代碼
3. **篩選股票** - 僅保留 4 碼股票代碼（上市股票）
4. **更新 K 線** - 獲取最近 20 天的 K 線數據
5. **計算 RSI** - 計算長期（14 天）和短期（6 天）RSI
6. **分析信號** - 識別潛在黃金交叉且 RSI 在目標範圍內的股票

## 篩選條件

程式會自動篩選滿足以下條件的股票：

- 股票代碼為 4 碼
- 近期出現黃金交叉（短期 RSI 向上穿越長期 RSI）
- 短期 RSI > 30 且 < 50
- 長期 RSI > 30 且 < 50

## 專案結構

```
StockAnalyzer/
├── main.py                 # 主程式入口
├── logging_config.json     # 日誌設定
├── api_key.yaml           # API 認證（不上傳到 Git）
├── README.md              # 本檔案
└── src/
    ├── __init__.py
    ├── parser.py          # RSI 指標計算
    ├── retriever.py       # K 線數據獲取
    └── utils.py           # 輔助函數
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

**Q: 如何調整 RSI 計算期間？**  
A: 修改 `main.py` 中的 `RetrieveOrder` 參數：
   - `long_term_range` - 長期 RSI 週期（預設 14）
   - `short_term_range` - 短期 RSI 週期（預設 6）
   - `max_update_range` - 向後回溯天數（預設 20）

## 授權

本專案僅供學習和研究使用。