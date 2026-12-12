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

本程式透過桌面 GUI 操作。直接執行主程式會開啟 GUI，版本資訊顯示於視窗標題區。

**設定**：所有設定（工作資料夾、API 憑證位置、外觀、記住的股票清單與視窗位置）存在 `%APPDATA%\StockAnalyzer\settings.json`，舊版放在程式資料夾的 `settings.json` 會在第一次啟動時自動複製過去。第一次開啟時會出現設定精靈，依序選擇工作資料夾、API 憑證 YAML 的位置（只記住路徑，不會複製或上傳金鑰；可先留空）與外觀；之後可從視窗右上角的「設定…」重新開啟。

**錯誤與完成通知**：執行失敗時會用白話說明可能原因與處理方式（例如檔案被 Excel 開著、API 憑證錯誤、網路中斷、找不到前一步的檔案），並可「開啟執行紀錄」（`main.log`）或複製錯誤訊息。執行超過 10 秒的工作結束時，如果視窗不在前景，工作列按鈕會閃爍並發出提示音。

**外觀**：使用 Windows 11 風格的 Sun Valley 主題與微軟正黑體，預設跟隨 Windows 的深色／淺色設定，可在視窗右上角「外觀」切換為淺色或深色（記在 `settings.json`）；上漲一律紅色、下跌綠色。視窗大小、位置、是否最大化與最後開啟的分頁會在關閉時記住，下次開啟還原。

**說明與提示**：分頁依每天的操作順序排列（首頁、下載計算與分析、買賣建議、買賣紀錄查詢、下單建議、試算規則，較少用的基本面報表與「說明」在最後）。滑鼠停在欄位名稱、策略或表格標題上約半秒會顯示白話說明（游標變成問號的欄位都有）；「說明」頁整理每天的操作步驟、三個步驟在做什麼、內建策略、回測與勝率怎麼算、買賣建議與資金配置的條件，以及試算規則怎麼看。

**首頁**：開啟程式時顯示。上方是今日流程的三個步驟（下載、計算、分析），依 `output` 裡該資料日期的檔案標示「已完成」「尚未執行」，或前一步之後又重跑過時標示「需重新執行」；按「一鍵執行」會從第一個未完成的步驟跑到分析（都完成時會先詢問是否全部重跑），每張卡片也可「只執行這一步」。股票清單、API 憑證等輸入沿用「下載、計算與分析」頁的設定，股票清單與 VIP 清單會記在 `settings.json`，下次開啟自動帶入。下方「今日重點」列出目前分析結果最後一個交易日的買入、賣出建議檔數與今日資金配置，並可開啟分析報告或 `output` 資料夾。

**目前分析結果**：視窗右上角的下拉選單決定「買賣紀錄查詢」「買賣建議」「試算規則」「下單建議」與首頁使用哪一份分析結果，預設為 `output` 裡最新的 `analyze_result.xlsx`，產生新的分析結果會自動切換；也可按「瀏覽…」選其他檔案。執行紀錄平常收合，視窗底部只顯示最後一行，按「展開執行紀錄」可看完整紀錄，發生錯誤時會自動展開。「下載、計算與分析」頁只顯示資料日期與下載設定，計算與分析的參數、目標價與策略收在「顯示進階設定」裡。

「基本面報表與股票清單」按「下載最新財報並篩選」，會從公開資訊觀測站下載上市與上櫃公司（金融業除外）最新一季的損益表、資產負債表與現金流量表，產生基本面報表與篩選後的股票清單；季度依申報期限（5/15、8/14、11/14、次年 3/31）自動判斷，報表的「財報季度」欄會註明。任何一份下載失敗就不產生名單。也可選取自己下載的三份 CSV，按「使用 CSV 篩選」。ROE 與 ROIC 以年初至該季的累計數計算，不同季度的數字不能直接比較；「下載、計算與分析」頁籤提供三個獨立按鈕，可依序下載股票資料、計算技術指標，再產生分析報表及選擇要啟用的 Tracker。「買賣紀錄查詢」會載入分析結果活頁簿，依股票分組，只整理各股票最新一段連續的 BUY 或 SELL 訊號；可按「最近連續買入訊號」或「最近連續賣出訊號」切換顯示，避免兩區同時佔用畫面。每筆訊號包含訊號日期、當日收盤價及相對最新有效收盤價的變化百分比；變化為正數顯示紅色，負數顯示綠色。載入完成後，可按「輸出整理結果」將這些訊號分別匯出至 Excel 工作表。「下單建議」可載入分析結果並登入 Shioaji，買入建議價取連續買入訊號收盤價最低值，賣出建議價取連續賣出訊號收盤價最高值；每筆限價 ROD 委託需逐筆確認，並可選整股張數或盤中零股股數：

MACD 的快線、慢線與訊號線 EMA 週期，以及 MACD 計算回溯天數，可在「下載、計算與分析」頁籤的「顯示策略參數」中調整；預設值為 5、13、4 與 60 日。計算回溯天數控制 MACD EMA 所使用的近期 K 線範圍，分析輸出日期仍由「技術指標回溯天數」控制；若 K 線回溯天數少於 MACD 計算回溯天數，系統會記錄警告並使用所有可用 K 線。若「技術指標回溯天數」大於 MACD 計算回溯天數，系統會記錄警告並自動把 EMA 計算範圍延長到涵蓋所有輸出日期；此時最早幾週的 MACD 缺少暖身期，若需要較穩定的數值，可把 MACD 計算回溯天數設為技術指標回溯天數再加約 30 日（需有足夠的 K 線）。計算時使用這些設定產生 DIF、Signal 與 Histogram=(DIF−Signal)×2，並分別寫入計算報表。MACD Short Swing Tracker 預設要求 DIF/Signal 的交叉狀態連續維持 3 個交易日才確認，並在每次訊號後預設冷卻 3 個交易日，冷卻期間不累積相反方向交叉的確認天數；確認天數及反向冷卻天數都可在策略參數中調整。相同方向不會重複發訊號，直到相反方向訊號出現。確認後的 DIF 上穿 Signal 且 DIF ≤ 0，或 DIF 絕對值 ≤ 0.5／小於收盤價 1% 時買入；確認後的 DIF 下穿 Signal、柱狀體連續兩日縮減並轉負，或持有滿 20 個交易日時賣出。啟用 MACD Tracker 時，其持倉退出賣出訊號優先於一般策略投票，以免其他策略的買入票延遲離場。MACD Tracker 預設不勾選，可在分析策略中單獨啟用或停用。

「Bottom Rebound」以長期 RSI 判斷是否位於低檔（一般 ≤ 30、VIP ≤ 40），並要求 BIAS 與收盤價較前一日上升，且**短期 RSI** 較前一日的變化大於「短期 RSI 變化下限」（預設 −10）。

「Volume & Chip Oscillation」策略使用下載的 OHLCV 資料，預設以總分至少 3 分作為買進門檻（滿分 5 分）：成交量高於包含當日的 20 日均量 1.5 倍得 2 分，高於 1.3 倍得 1 分；收盤達 10 日新低得 2 分，或為 13 日區間次低得 1 分；收紅 K 或有有效下影線得 1 分。各條件權重、放量倍數、低點回溯區間及買進門檻均可在策略參數中調整；新低與次低以收盤價排序判定，兩個區間都包含當日。此策略依設定只產生買進訊號，不自行產生賣出訊號；它使用價量資料，不代表直接計算法人籌碼流向。

「下載、計算與分析」等可捲動頁面可將滑鼠移到內容區域（包含輸入欄位或按鈕上）後使用滾輪上下瀏覽。

```bash
python main.py
```

**工作資料夾**：下載的資料、計算與分析報表、HTML 圖表、`main.log`、收盤價快取 `.stock_close_cache.sqlite3` 與下單稽核紀錄 `order_audit.jsonl` 都存放在工作資料夾，預設為程式所在資料夾。視窗上方「工作資料夾」右側的「變更…」可改成其他資料夾（例如不在 OneDrive 同步範圍內的本機資料夾），設定會存到 `%APPDATA%\StockAnalyzer\settings.json`，下次啟動沿用；變更時可選擇把收盤價快取複製過去，避免重新下載約一年的資料，原資料夾的其他檔案不會移動。也可以用環境變數 `STOCK_ANALYZER_DATA_DIR` 指定，優先於 `settings.json`。

三個按鈕會在工作資料夾的 `output` 資料夾分別產生 `{日期}_stock_data.xlsx`、`{日期}_calculate_report.xlsx` 和 `{日期}_analyze_result.xlsx`；分析另會產生 HTML 分析報告 `{日期}_analysis_report.html`。計算需先完成下載，分析需先完成下載及計算。「K 線回溯天數」預設為 650 個工作日（約兩年半的交易資料），「技術指標回溯天數」預設為 540 日（約兩年；較長的歷史讓每檔股票累積更多筆交易，勝率較可信，也不會只涵蓋單一段多頭或空頭行情）。頁面上方的設定依使用的步驟分成「共用設定」（資料日期）、「下載設定」（股票清單、K 線回溯天數、API 憑證）、「計算設定」（技術指標回溯天數、RSI 與移動平均週期）與「分析設定」（VIP 清單、成交價、滑價）。「分析設定」可選擇交易績效的成交價（隔日開盤價或訊號當日收盤價）與每邊滑價百分比，只影響績效、勝率與買賣建議，不影響買賣訊號本身。

「目標價策略（計算）」區塊可選擇計算步驟使用的目標價算法，計算報表會多出 `Target Prices`（每檔股票每日的目標價）與 `Target Price Strategy`（所用策略與參數）兩張工作表。選好策略後，區塊只顯示該策略的參數；其他策略的參數不會送出，維持預設值：
- ATR 倍數：收盤價 + 倍數 × ATR；ATR 為近 N 日真實波幅（當日最高 − 最低、與前一日收盤的差距取最大）的平均，預設 2 × 14 日。
- 近期高點：近 N 日（含當日）的最高價，預設 60 日。
- 布林通道上緣（預設）：N 日收盤均價 + 倍數 × 標準差，預設 20 日、2 倍。

ATR 與近期高點需要股票資料中的最高價、最低價。回溯期間不足的日期沒有目標價。分析時會讀入目標價，在 `Analyze Result` 每檔股票的 Close、Open 列下方加上 Target Price 列；HTML 分析報告的訊號明細與滑鼠提示、「訊號明細」工作表都會顯示訊號當日的目標價（括號內為相對收盤價的漲幅）。用較舊、沒有目標價工作表的計算報表分析時，則不顯示目標價。

`{日期}_analyze_result.xlsx` 除了 `Analyze Result` 工作表（每檔股票有 Evaluation、Close、Open、Target Price 與各策略列）外，另存有與 HTML 分析報告相同的資訊：「訊號明細」（每個買賣點的判斷策略、平倉淨報酬與前一交易日美股各指數漲跌幅）、「交易績效」（每筆交易，含實際進出場日與出場訊號日）、「個股績效」（交易筆數、已平倉勝率、累計淨報酬）、「前一交易日美股」（分析日期對應的美股）與「回測設定」（本次的成交價模式與滑價）。「買賣建議」、「買賣紀錄查詢」重新計算績效時都會使用檔案裡的「回測設定」；沒有這張工作表的舊檔案會照舊以訊號當日收盤價、不計滑價計算，與當時存下的績效一致。「買賣紀錄查詢」載入這個檔案後，每個訊號會顯示判斷策略與前一交易日美股，每檔股票標題顯示已平倉勝率與累計淨報酬；較舊、沒有「訊號明細」工作表的檔案仍可載入，只是不會有美股欄位。

**產業資金流向**：HTML 分析報告最上方（前一交易日美股下方）有產業資金流向泡泡圖，可切換最近 1、5、20 個交易日，同樣的數字也存在分析結果的「產業資金流向」工作表。每個泡泡是一個證交所／櫃買中心產業：橫軸為產業漲跌幅（依個股成交金額加權），縱軸為資金流向（該產業成交金額佔全市場的比重，減去前 20 個交易日的比重，單位為百分點；大於 0 代表資金流入），泡泡大小為成交金額，紅色上漲、綠色下跌；滑鼠移到泡泡上可看成交比重與成交金額前三名，各產業明細表依資金流向排序。資料來自下載步驟快取的全市場每日行情，不另外消耗 Shioaji 流量；成交金額以收盤價×成交量估算（與實際成交金額相差約 1%），不含 ETF。下載步驟會順便把每檔股票的產業存進收盤價快取，所以第一次使用前需要重新執行一次「下載」；快取的交易日不夠某個期間使用時（至少要有該期間、前一個交易日與一個比較用的交易日），該期間的分頁不會出現。

「買賣建議」頁面選擇 `analyze_result.xlsx` 後按「載入建議」：
- 買入建議：最近一段連續訊號為買入（中間的觀望日不中斷連續），已平倉交易至少 8 筆（避免少數幾筆交易就因運氣達到高勝率；同一段歷史既用來挑股票又用來算勝率，筆數太少時勝率會被高估。預設 540 個交易日的歷史中，每檔股票約平倉 6 筆，8 筆約保留交易最多的六分之一），且已平倉勝率超過 60.0%（勝負以扣除成本後的淨報酬判斷）；依最近買入日期由近到遠排序，同日再依近 20 日波動度由高到低排序，也就是建議的買進順序。
- 今日資金配置：報告、信件與 GUI 的買賣建議最上方，依「分析設定」的可用資金（預設 10 萬元）與每筆買進金額（預設 1 萬元），從今天出現買入訊號的買入建議依序配置，列出每檔可買的股數（可買零股，以收盤價加手續費估算）與金額；資金不足的依序列為候補。已持有的股票出現買入訊號視為加碼，同樣佔一筆。排序依據：以 2024-08 到 2026-11 的資料模擬「每個買入訊號買相同金額（含加碼）、賣出訊號只在獲利時才賣」，用固定資金比較不同的挑選順序；先買波動度最高的股票，在 12 個重疊的一年期間中有 11 個勝過隨機挑選（以 50 萬元、每筆 2.5 萬元測試，平均多約 10 個百分點，最大回撤多 2～3 個百分點；以預設的 10 萬元、每筆 1 萬元測試，平均多約 5 個百分點，12 個期間中有 7 個勝過隨機，優勢主要在 2025 年下半年以後），各股過去的勝率或每日報酬則不比隨機好；反過來先買波動度最低的股票，12 個期間全部輸給隨機。這是依規則計算的結果，不是投資建議。
- 賣出建議：最近一段連續訊號為賣出，且毛報酬大於 0%；毛報酬 = 最新一次賣出訊號收盤價 ÷ 前一段連續買入訊號收盤價的平均 − 1；依最新賣出日期由近到遠排序，同日再依毛報酬排序。
- 目標價：買入建議顯示最近一次買入訊號當日的目標價及相對收盤價的漲幅；賣出建議顯示前一段最後一次買入訊號當日的目標價（買入目標價），可對照賣出價是否達標。每日報告信件的建議摘要也會列出目標價。

視窗上方的「前一交易日美股」會在開啟時自動載入 S&P 500、那斯達克、道瓊工業、費城半導體與台積電 ADR 在前一個美股交易日的收盤與漲跌幅（上漲紅色、下跌綠色），可按「重新整理」更新。資料來自 Yahoo Finance 公開日線資料，不需 API 金鑰；對台股日期 T，取美東日期早於 T 且已收盤的最後一個美股交易日（例如台股週一對應美股上週五，美股盤中尚未收盤的交易日不計入）。分析時也會依「資料日期」把同樣的資訊放在 HTML 分析報告最上方，並在每個買賣點的滑鼠提示與訊號明細表的「前一交易日美股」欄，顯示該訊號日的前一個美股交易日各指數漲跌幅（整段分析期間只抓取一次美股資料）；無法連線時只會記錄警告並註明無法取得，不影響分析。

HTML 分析報告（`{日期}_analysis_report.html`，舊版名稱為 `signal_charts.html`）由上而下依序是前一交易日美股、產業資金流向、整體績效、買賣建議、過去建議追蹤與各股票圖表。「買賣建議」與 GUI「買賣建議」頁面的條件相同，列出所有買入建議（最近買入日、連續買入次數、收盤價、目標價、已平倉勝率、累計淨報酬、判斷策略）與賣出建議（賣出日、賣出價、前段買入次數與平均買入價、毛報酬、判斷策略），點選代號可跳到該股票的圖表；買入建議與賣出建議預設展開，點選標題可收合。每次分析都會把當天的買賣建議記在收盤價快取（`.stock_close_cache.sqlite3`）裡，重跑同一天會覆蓋該天的紀錄；「過去建議追蹤」以建議當天的收盤價為起點，統計 5 與 20 個交易日後的平均報酬、判斷正確的比例（買入建議上漲、賣出建議下跌）與買入建議在期間內最高價達到目標價的比例，並列出最近 20 天各日建議的平均報酬。後續交易日還不夠的天數會顯示「—」。各股票圖表中，滑鼠移到買賣點可看到觸發該訊號的策略，圖表下方另列出訊號明細與交易績效。每檔股票的「訊號明細」與「交易明細」表格預設收合（標題會顯示筆數），點選標題即可展開需要的股票；交易績效的摘要（交易筆數、已平倉勝率、累計淨報酬）不會收合。在 Chrome 或 Edge 用 Ctrl+F 搜尋時，符合的明細會自動展開：
- 只做多：SELL 之前的每個 BUY 都買進相同股數，進場價為這些 BUY 成交價的平均；第一個 SELL 全數出場，空手時的 SELL 忽略。尚未出場的部位以所有 BUY 的平均價對比最新收盤價計算未實現報酬。
- 成交價依「回測設定」：預設為**隔日開盤價**，因為訊號要等收盤後才確定，BUY／SELL 都在下一個交易日的開盤價成交（遇到週末或缺開盤價的日子順延）；最後一個交易日的訊號還沒有隔日開盤價，視為尚未成交（BUY 不建立部位、SELL 不出場）。也可改選「訊號當日收盤價」，即舊版的理想情境。
- 滑價（預設每邊 0.1%）讓每筆買進價加價、賣出價減價，持倉中部位的標記價也減價；設為 0 即不計滑價。
- 毛報酬 = 出場價 ÷ 平均進場價 − 1；淨報酬另扣除買賣手續費各 0.1425%（未計折扣與最低手續費）及賣出證交稅（股票 0.3%、代號 00 開頭的 ETF 0.1%）。平倉的 SELL 標記（在訊號日上）會直接顯示淨報酬；交易績效表的進出場日期是實際成交日。
- 每檔股票顯示交易筆數、已平倉勝率（以淨報酬判斷）與逐筆複利的累計淨報酬；報告最上方的「整體績效」彙總所有股票的交易筆數、勝率與平均每筆淨報酬。
- 報酬未考慮資金配置。

股票資料下載需要有效的 Shioaji API 憑證。GUI 可選取 API YAML 檔案及憑證區段名稱（預設為 `SecondKey`，可依 YAML 內容調整）。

下載時優先使用 Shioaji `daily_quotes`：每個交易日一次請求即可取得所有股票的日 OHLCV。若 `daily_quotes` 回傳的交易日不到要求天數的一半（例如 API 無法提供較舊日期），會自動改為逐檔下載 1 分 K 並彙整為日 K（開盤取第一根、最高／最低取極值、收盤取最後一根、成交量加總）。股票清單中的代號會自動補回前導零（Excel 常把 `0050` 存成 `50`）。

下單頁預設使用 Shioaji 模擬模式。正式模式需提供 CA 憑證檔、憑證密碼及身分證字號；CA 密碼僅在本次登入期間使用，不會寫入設定檔。登入後須選擇證券帳戶，每筆委託均需確認；整股數量以張為單位，盤中零股以股為單位。委託價若超出商品合約當日漲跌停範圍會被拒絕、不會送出。每筆委託嘗試與結果（rejected／requested／submitted／failed）都會附加記錄到工作資料夾的 `order_audit.jsonl`；若無法寫入稽核紀錄，委託不會送出。請在送出前再次核對模式、帳戶、價格及數量。

### 自訂策略（rules.yaml）

在工作資料夾放一個 `rules.yaml`，就能用公式寫自己的買賣策略。每個啟用的策略在分析時和內建策略一起投票（買入票多於賣出票就是買入，反之賣出），分析結果、報告與回測都會多一列以策略名稱為標題的訊號：

```yaml
strategies:
  - name: 超跌量增
    buy: rsi(14) < 30 and volume > ma(volume, 20) * 1.5 and close > open
    sell: rsi(14) > 70 and close < prev(close)
  - name: 均線突破
    buy: cross_above(close, ma(close, 20))
    enabled: false        # 暫時停用
```

- `buy`、`sell` 至少寫一個；兩個同一天都成立時那天不投票。名稱不可與內建策略或 Evaluation、Close、Open、Target Price 相同。
- 價格：`open`、`high`、`low`、`close`、`volume`，`ret` 是當日漲跌幅（%）。
- 函式：`log(x)`、`sqrt(x)`、`ma(x, n)`、`ema(x, n)`、`stdev(x, n)`、`highest(x, n)`、`lowest(x, n)`（含當日）、`prev(x, n)`（n 個交易日前，省略 n 為前一天）、`rsi(n)`、`bias(n)`（與計算報表的 RSI、乖離率算法相同）、`atr(n)`、`abs(x)`、`max(a, b)`、`min(a, b)`、`cross_above(a, b)`、`cross_below(a, b)`。天數 `n` 必須是正整數。
- 運算：`+ - * /`、`< <= > >= == !=`、`and`、`or`、`not` 與括號。只接受上面這些名稱，不能執行其他程式碼；所有函式只看當天與之前的資料。
- 公式以下載的全部歷史計算，所以分析期間第一天的 20 日均線就有值；資料不足或停牌的日子條件視為不成立。
- 寫錯的策略（拼錯名稱、天數不是整數等）會在執行紀錄顯示原因並略過，其他策略照常分析。

**買入建議的篩選與排序**：同一個檔案加上 `buy_suggestions`，以分析的最後一天計算：

```yaml
buy_suggestions:
  filter: close < 300 and ma(volume, 20) > 1000000   # 不符合的股票不列入買入建議與今日資金配置
  rank: stdev(log(close / prev(close)), 20) * 100     # 同一天由高到低排序（取代波動度）
  label: 公式波動度                                    # 報告中排序欄的名稱，預設「自訂排序」
```

- `filter` 與 `rank` 可只寫一個；沒有 `rank` 時仍依近 20 日波動度排序。`rank` 要由低到高就加負號（例如 `-rsi(14)`）。
- 報告、信件與 GUI 的買入建議會顯示排序值與篩選條件，並列出被篩選排除的股票；篩選只作用在買入建議，賣出建議不受影響。
- 上面的 `rank` 就是內建的波動度：以 11/6 的資料比對，28 檔買入建議的順序與資金配置完全相同。

**回測出場條件**：預設每個賣出訊號都全數賣出。在 `rules.yaml` 寫 `exit` 就改成持有部位時，每個交易日收盤檢查這個條件，成立才全數賣出（成交方式與賣出訊號相同，買入訊號當天不檢查）：

```yaml
exit: sell_signal and profit > 0      # 出現賣出訊號且賺錢才賣，賠錢就繼續持有
# exit: sell_signal or held_days >= 60 or profit < -15
```

- 可用：`sell_signal`（當天出現賣出訊號）、`profit`（以當天收盤賣出的淨報酬 %，已扣手續費、交易稅與滑價）、`held_days`（持有交易日數）、`buy_count`（買進次數，含加碼）、`entry_price`（平均買進價），以及 `close`、`ret` 和以收盤價計算的函式（例如 `close < ma(close, 20)`）。`profit` 等部位數值不能放進 `ma` 等看歷史的函式。
- 出場條件會改變回測的交易、勝率與報酬，買入建議用的已平倉勝率也跟著改變；賣出建議仍依訊號判斷。條件存在分析結果的「回測設定」，報告的整體績效會註明。
- 以 11/6 的資料比對：`exit: sell_signal` 與不寫完全相同（1,323 筆交易）。`sell_signal and profit > 0` 的已平倉勝率 98.8%、平均淨報酬 +13.4%（現行為 86.7%、+11.4%），持倉中 158 筆平均 -17.3%；勝率不是 100% 是因為在訊號當天收盤判斷是否獲利，隔天開盤才成交。

例如內建的 Top Pullback 可以寫成 `sell: rsi(14) >= 70 and bias(5) < prev(bias(5))`：以 11/6 的資料比對，200 檔 540 天的訊號只有分析期間第一天 1 格不同（內建策略那天沒有前一天的乖離率）。

**試算規則**：寫進 `rules.yaml` 之前，可以在 GUI 的「試算規則」頁先試。試算使用視窗上方的「目前分析結果」（同一個資料夾要有同日期的 `stock_data.xlsx`），在買入、賣出、出場三欄勾選要用的條件後按「試算」，會用分析結果的期間回測這幾個版本：

- 目前的訊號：分析結果原本的訊號與回測設定。
- 目前的訊號＋出場條件：有勾選出場條件時，同樣的訊號改用它賣出。
- 加入投票：這條策略和分析結果的策略一起投票，接近寫進 `rules.yaml` 後重跑分析的結果。Drawdown Refill 以合併後的買入價為下一次的基準，多一票會讓它之後的訊號略有不同，試算沒有重算這部分：以 11/8 的資料比對，108,000 格訊號中 53 格不同，已平倉 1,344 筆（重跑 1,345 筆），平均報酬差不到 0.05 個百分點。
- 只用這條策略：有買入條件時，買入條件成立就買、賣出條件成立就賣。

條件不用自己寫公式：每一欄列出可用的條件，數字（天數、門檻、倍數）可以改，「高於／低於」「向上／向下穿越」等方向用下拉選單選，勾選的條件依「全部成立」或「任一成立」組合。每欄下方會即時顯示組合出的公式，試算滿意後可以直接複製到 `rules.yaml`。

- 買入、賣出：RSI、收盤價與均線、均線交叉、乖離率、成交量放大、收紅／收黑、當日漲跌幅、創近期新高／新低、長下影線、平均真實波幅（相對收盤價）。買入與賣出的預設方向相反（例如 RSI 買入預設低於 30、賣出預設高於 70）。
- 出場：出現賣出訊號、以當天收盤賣出的淨報酬、持有天數、收盤價與均線、買進次數；都不勾就是每個賣出訊號都賣出。

每個版本列出全期間與前後兩半（依進場日）的買進次數、已平倉筆數與勝率、平均淨報酬、每持有一日的報酬、持倉中部位，以及「全部平均」（含持倉中部位，以最新收盤價計算）。「隨機挑選」把每檔股票的訊號套到隨機另一檔股票的股價上，重複 50 次：交易的時間和次數不變、只換股票，「勝過隨機」是全部平均高於幾成的隨機結果。前後兩半都比較好、也勝過隨機，才比較可能不是剛好配合這段行情。比較時看「全部平均」，不要只看已平倉：例如 `exit: sell_signal and profit > 0` 的已平倉勝率是 98.8%，但虧損的部位只是還沒賣，以 11/8 的資料試算，全部平均 +9.4%，隨機挑選反而是 +9.8%（只勝過 20% 的隨機結果），前半段更全部輸給隨機。第一次試算要讀取 Excel（約 20 秒），同一個檔案之後的試算約 10～20 秒。

### 開發與測試

安裝開發依賴後，執行 lint、型別檢查與測試；只想跑測試時 `python -m pytest` 不需要額外套件。加上 `--cov` 會檢查覆蓋率門檻（95%，包含 `src/gui/` 的 GUI 程式；部分 GUI 測試需要可用的 Tk 顯示環境，沒有時會自動略過）：
```bash
pip install -r requirements-dev.txt
python -m ruff check .
python -m mypy
python -m pytest --cov=src --cov=main
```
GitHub Actions（`.github/workflows/ci.yml`）會在 push 與 pull request 時於 Windows、Python 3.10／3.13 執行相同檢查。

建議每個 clone 啟用一次 `.githooks/pre-push`：每次 `git push` 前會先在本機跑同樣的 lint、型別檢查與測試，任何一項失敗就不會推送，避免 GitHub 上的 CI 失敗沒被注意到（緊急時可用 `git push --no-verify` 略過）：
```bash
git config core.hooksPath .githooks
```

**發布新版本**：把 `CHANGELOG.md`「未發布」的內容移到新版本標題下（`## X.Y.Z - YYYY-MM-DD`），更新 `main.py` 的 `APP_VERSION` 與 `pyproject.toml` 的 `version`（測試會檢查三者一致），commit 為 `chore: release X.Y.Z`，再於該 commit 建立同名的 annotated tag（`git tag -a X.Y.Z -m "..."`）。

### 打包成執行檔（.exe）

用 PyInstaller（已列在 `requirements-dev.txt`）把 GUI 打包成不需安裝 Python 的 Windows 程式：
```bash
pip install -r requirements-dev.txt
python -m PyInstaller StockAnalyzer.spec --noconfirm
```
完成後在 `dist\StockAnalyzer\` 資料夾（約 130 MB），執行其中的 `StockAnalyzer.exe`。要給別台電腦用，把整個 `dist\StockAnalyzer` 資料夾壓縮後複製過去，不能只複製 exe（程式需要旁邊的 `_internal` 資料夾）。打包成資料夾而不是單一 exe，是為了啟動較快、Shioaji 的原生程式庫也比較穩定。

- 執行檔的程式資料夾就是 exe 所在的資料夾，`api_key.yaml` 預設在 exe 旁邊（也可在「設定…」指定其他位置）；`settings.json` 存在 `%APPDATA%\StockAnalyzer`，重新安裝或更新不會遺失。
- 沒有主控台視窗，訊息請看工作資料夾的 `main.log`。
- 執行檔未經數位簽章，第一次執行時 Windows SmartScreen 可能顯示警告，按「其他資訊」→「仍要執行」即可。
- `build\` 與 `dist\` 是打包產物，不會提交到版本控制。
- 專案在 OneDrive 資料夾內時，OneDrive 會把 `dist` 裡的檔案換成雲端預留位置，重新打包會出現 `PermissionError: [WinError 5]`。先在 PowerShell 執行 `Remove-Item .\dist -Recurse -Force` 刪掉舊的 `dist` 再打包即可（下面的打包腳本預設輸出到 OneDrive 以外，沒有這個問題）。
- `StockAnalyzer.exe --smoke-test` 會開啟主視窗約 2 秒後自動關閉並回傳 0，用來確認打包後的程式能正常啟動。

### 安裝程式

`scripts\build_installer.ps1` 一次完成打包 exe、啟動測試（`--smoke-test`，用空的暫存工作資料夾）與產生安裝檔：
```powershell
.\scripts\build_installer.ps1 -Python ..\venv\Scripts\python.exe
```
產物放在 `%LOCALAPPDATA%\StockAnalyzerBuild`（可用 `-OutputDir` 改位置）：`dist\StockAnalyzer\` 是程式資料夾，`StockAnalyzer-X.Y.Z-setup.exe` 是安裝檔。產生安裝檔需要 [Inno Setup 6](https://jrsoftware.org/isinfo.php)（`winget install JRSoftware.InnoSetup`）；沒安裝時腳本只打包 exe 並提示。

- 安裝程式（`installer\StockAnalyzer.iss`）裝在目前使用者的 `%LOCALAPPDATA%\Programs\StockAnalyzer`，不需要系統管理員權限；會建立開始功能表捷徑，可選擇建立桌面捷徑，並可從「設定 → 應用程式」解除安裝。
- 安裝新版直接執行新的安裝檔即可覆蓋（程式開著時會提示關閉）；設定在 `%APPDATA%\StockAnalyzer`、資料在自己選的工作資料夾，更新或解除安裝都不會動到。
- 推送版本 tag（例如 `4.20.0`）時，GitHub Actions（`.github/workflows/release.yml`）會在 Windows 上跑測試、打包並把安裝檔附加到同名的 GitHub Release；在 Actions 頁面手動執行則只打包，安裝檔放在該次執行的 artifact。

### 每日自動報告（GitHub Actions）

`.github/workflows/daily-report.yml` 會在每個工作日 UTC 09:17（台灣時間 17:17；避開整點的排程尖峰，GitHub 排程仍可能延遲）以 `etf_200.xlsx` 執行「下載 → 計算 → 分析」（參數與勾選的策略都與 GUI 預設值相同，MACD Short Swing 預設不啟用），再把當天的 HTML 分析報告 `analysis_report.html` 寄到信箱（只附這一個檔案）。信件內文附前一交易日美股與買賣建議摘要（各列出前 20 檔，完整清單在報告的「買賣建議」）；報告超過 8 MB 時會壓縮成 zip 附加。當天沒有交易資料（休市日）時只寄簡短通知；執行失敗時會寄出錯誤訊息。報告與 `analyze_result.xlsx` 也會保留在該次 Actions 執行的 Artifacts 14 天。下載的每日行情（`daily_quotes`，含休市日紀錄）會存在 `.stock_close_cache.sqlite3` 並由 Actions 快取保存，即使執行失敗或被取消也會存檔：第一次執行需要逐日下載約一年的資料（較久，上限 180 分鐘，紀錄中每 10 個交易日顯示一次進度與 Shioaji 剩餘流量；當日剩餘流量低於 50 MB 時會停止下載以免超過上限，已下載的部分保留在快取，下次執行接續），之後每天只會下載新的交易日。GitHub 有時會略過排程，所以 19:17 與 21:17 另有兩次補跑：每次寄出報告（或休市通知）都會記在快取裡，補跑時若當天已經寄過就直接結束；若是由補跑寄出，信件開頭會註明主要排程沒有準時執行。GitHub 的排程可能延遲好幾個小時，自動執行若在當天 14:30 收盤前才啟動（例如半夜），會補寄前一個工作日的報告；週末才啟動時也是補寄星期五的報告；收盤前寄出的信也不算當天已寄出。14:30 到 17:00 之間啟動而當日行情還沒公布時，不會當成休市日，也不寄信，留給之後的排程再試。最近 14 天內沒有資料的日期每次都會重新查詢，避免把較晚公布的行情誤記成休市日。執行失敗不算寄出，補跑會再試一次。排程只會在預設分支（master）執行，也可以在 GitHub 的 Actions 頁面選「Daily report → Run workflow」手動執行（可指定日期）。

快取超過 7 天沒有使用就會被 GitHub 刪除。行情可以重新下載，但「過去建議追蹤」記錄的每日建議無法重建，所以每次執行後都會把它匯出成 `suggestion_history.csv`，存到 repo 的 `data` 分支（內容沒變時不會產生新 commit）。下次執行時若快取裡少了某些日期，會先從 `data` 分支補回來。如果還原失敗，備份步驟會拒絕覆蓋，不會讓已備份的日期消失。本機也可以手動備份或還原：`python -m src.suggestion_history export|import suggestion_history.csv`。

第一次使用前，到 GitHub repo 的 **Settings → Secrets and variables → Actions → New repository secret** 新增：

| Secret | 內容 |
|---|---|
| `SHIOAJI_API_KEY` | Shioaji API Key |
| `SHIOAJI_SECRET_KEY` | Shioaji Secret Key |
| `SMTP_USERNAME` | 寄件 Gmail 帳號，例如 `you@gmail.com` |
| `SMTP_PASSWORD` | Gmail「應用程式密碼」（Google 帳戶需開啟兩步驟驗證，再到 https://myaccount.google.com/apppasswords 產生；不是 Gmail 登入密碼） |
| `MAIL_TO` | 選填，收件人；未設定時寄給 `SMTP_USERNAME`。多位收件人以逗號、分號或換行分隔，例如 `a@gmail.com, b@yahoo.com.tw`（每位收件人都看得到彼此的信箱）；格式錯誤時會直接報錯而不會漏寄 |

本機可先預覽信件而不寄出（需要 Shioaji 憑證 YAML；`--skip-download` 可改用 `output` 資料夾中既有的 `{日期}_stock_data.xlsx`）：
```bash
python -m src.daily_report --date 2026-10-29 --api-key path/to/api_key.yaml --dry-run
```
信件會存成 `output/{日期}_daily_report.eml`，可用 Outlook 等郵件程式開啟。

#### 用 cron-job.org 定時啟動

GitHub 的排程在這個 repo 從未執行過（停用再啟用也一樣），所以改由免費的 [cron-job.org](https://cron-job.org) 每個工作日呼叫 GitHub API，以「手動執行」的方式啟動 Daily report。上面的 GitHub 排程仍然保留；當天已寄出時，排程與外部觸發都會直接結束，不會重複寄信。

1. **建立 GitHub token**：GitHub 右上角頭像 → **Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**。
   - Repository access 選 **Only select repositories → StockAnalyzer**。
   - Permissions 的 **Actions** 選 **Read and write**，其他權限都不用開。
   - 記下到期日，到期前要重新產生，並更新 cron-job.org 裡的 token。
2. **在 cron-job.org 建立兩個 job**（Create cronjob → Advanced）：

   | 欄位 | 17:17 主要執行 | 19:17 補跑 |
   |---|---|---|
   | URL | `https://api.github.com/repos/corgi8cm/StockAnalyzer/actions/workflows/daily-report.yml/dispatches` | 同左 |
   | Schedule | 自訂：每週一到五 17:17，時區 `Asia/Taipei` | 每週一到五 19:17，時區 `Asia/Taipei` |
   | Request method | `POST` | `POST` |
   | Headers | `Authorization: Bearer <token>`、`Accept: application/vnd.github+json`、`X-GitHub-Api-Version: 2022-11-28`、`User-Agent: cron-job.org` | 同左 |
   | Request body | `{"ref":"master","inputs":{"skip_if_sent":"true"}}` | `{"ref":"master","inputs":{"skip_if_sent":"true","catch_up":"true"}}` |

3. **測試**：在 cron-job.org 對 17:17 的 job 按 **Test run**，回應是 `204` 就代表成功，GitHub 的 Actions 頁面會出現一筆新的 Daily report。如果當天已經寄過信，這一筆大約 1 分鐘就會結束。回應是 `401` 代表 token 錯誤，`403` 或 `404` 則是 token 權限或 repo 設定不對。

### 程式流程

1. **登入與下載** - 使用 API 認證登入 Shioaji，下載分析所需的歷史資料
2. **計算指標** - 依照 GUI 輸入的週期計算 RSI、MA、BIAS、量能、漲勢資料及目標價
3. **執行策略** - 僅評估本次勾選的 Tracker，並套用各策略參數
4. **產生報表** - 輸出 Excel 分析結果、訊號歷史圖表及交易摘要

## 專案結構

```
StockAnalyzer/
├── main.py                 # 日誌設定與 GUI 啟動入口
├── logging_config.json     # 日誌設定
├── pyproject.toml          # pytest、coverage、ruff、mypy 設定
├── requirements.txt        # 執行依賴（鎖定版本）
├── requirements-dev.txt    # 開發／測試／打包依賴
├── StockAnalyzer.spec      # PyInstaller 打包設定（.exe）
├── installer/              # Inno Setup 安裝程式設定
├── scripts/                # build_installer.ps1：打包 exe 並產生安裝檔
├── tests/                  # 單元與流程回歸測試
└── src/
    ├── analysis.py         # 逐股策略評估與分析結果報表
    ├── analyze_result.py   # 讀取 Analyze Result 工作表（價格列、策略列與訊號）
    ├── api.py              # 憑證載入、Shioaji 生命週期與商品合約查詢
    ├── backtest.py         # 回測成交（隔日開盤／滑價）、交易配對、成本與報酬
    ├── daily_report.py     # 每日自動分析與寄送報告（GitHub Actions）
    ├── data_processor.py   # CSV、日期、股票代號及股票清單工具
    ├── gui/                # Tkinter 視窗
    │   ├── app.py          # 主視窗、美股橫幅與關閉流程
    │   ├── base.py         # 共用狀態、執行紀錄與訊息分派（_on_<kind>）
    │   ├── background.py   # 背景執行與錯誤回報
    │   ├── home_tab.py     # 首頁：今日流程、一鍵執行與今日重點
    │   ├── analysis_picker.py # 各頁共用的「目前分析結果」
    │   ├── help_texts.py   # 欄位、表格欄與「說明」頁的白話說明
    │   ├── help_tab.py     # 說明頁
    │   ├── tooltip.py      # 滑鼠停留提示
    │   ├── theme.py        # 淺色／深色主題、字型與色彩
    │   ├── appearance.py   # 外觀切換、圖示與視窗位置記憶
    │   ├── assets/         # 程式圖示（app.ico、app.png）
    │   ├── setup_wizard.py # 第一次使用的設定精靈
    │   ├── error_dialog.py # 白話錯誤說明視窗
    │   ├── notify.py       # 長時間工作完成時的工作列提示
    │   ├── workflow_tab.py # 下載／計算／分析與基本面表單
    │   ├── history_tab.py  # 買賣紀錄查詢
    │   ├── suggestion_tab.py # 買賣建議
    │   ├── rule_trial_tab.py # 試算規則
    │   ├── order_tab.py    # 下單登入、建議委託與登出
    │   └── order_review.py # 委託批次審核視窗與送出
    ├── gui_forms.py        # GUI 表單欄位定義與輸入驗證
    ├── models.py           # 設定與資料模型
    ├── paths.py            # 程式資料夾、工作資料夾與 %APPDATA% 的 settings.json
    ├── parser.py           # RSI、MA、BIAS、MACD、量能、漲勢與目標價（向量化計算）
    ├── report_generator.py # Excel 報表建構
    ├── price_adjustment.py # 除權息、分割與減資的股價還原
    ├── retriever.py        # 日 K 下載與價格快取
    ├── rule_conditions.py  # 試算規則可勾選的條件與參數
    ├── rule_trial.py       # 試算規則：前後兩半與隨機挑選比較
    ├── rules.py            # 自訂策略公式（rules.yaml）
    ├── statement_source.py # 從公開資訊觀測站下載三種財報
    ├── sector_flow.py      # 產業資金流向（成交比重變化、漲跌幅）與產業分類快取
    ├── sector_flow_html.py # 產業資金流向泡泡圖
    ├── signal_report.py    # 訊號整理與 HTML 分析報告
    ├── suggestions.py      # 買賣建議篩選
    ├── trade_report.py     # 個股訊號／交易／績效與分析結果附加工作表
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
- 股價會還原除權息、分割、面額變更與減資：下載時向證交所與櫃買中心查詢每次的「參考價 ÷ 前一日收盤價」，把那天以前的開高低收乘上這個係數（會改變股數的分割、面額變更與減資，也換算成交量）。最近的價格就是實際價格，較早的價格會和當時的成交價不同，報酬則包含股利。套用的清單在 `{日期}_stock_data.xlsx` 的「價格還原」工作表；舊的資料檔要重新下載才會還原。快取保存的是未還原的原始價格。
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