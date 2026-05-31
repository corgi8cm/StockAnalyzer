import argparse
import datetime
import json
import logging
import logging.config
import numpy as np
import pandas as pd
import shioaji as sj
import yaml
import pdb

from pathlib import Path
from openpyxl import Workbook
from tqdm import tqdm
from typing import Callable

from src.parser import RSI, Volume
from src.retriever import RetrieveOrder, Retriever
from src import utils

logging_config_path = Path(__file__).parent.joinpath("logging_config.json")
with logging_config_path.open("r", encoding="utf-8") as file:
    logging_config = json.load(file)

logging.config.dictConfig(logging_config)
logger = logging.getLogger(__name__)


def code_len_4(c: utils.CodeInfo) -> bool:
    return len(c.code) == 4


def read_csv_auto_encoding(path: Path) -> pd.DataFrame:
    for enc in ["utf-8", "cp950", "big5", "latin1"]:
        try:
            return pd.read_csv(path, encoding=enc)
        except UnicodeDecodeError:
            continue
    return pd.read_csv(path, encoding="latin1", engine="python", errors="replace")


def to_num(series: pd.Series) -> pd.Series:
    return pd.to_numeric(
        series.astype(str).str.replace(",", "", regex=False).str.replace("--", "0", regex=False),
        errors="coerce",
    ).fillna(0)


def run_stock_analyze(
    api: sj.Shioaji, 
    analysis_date: datetime.date, 
    df_ranked: pd.DataFrame
) -> None:
    rsi_retrieve_order = RetrieveOrder(
        max_update_range=20,
        long_term_range=14,
        short_term_range=6,
    )
    volume_retrieve_order = RetrieveOrder(
        max_update_range=10,
        long_term_range=5,
        short_term_range=1,
    )
    max_update_range = max(
        rsi_retrieve_order.max_update_range,
        volume_retrieve_order.max_update_range,
    )

    retriever = Retriever(api)
    d = analysis_date or datetime.date.today()
    logger.info(f"Updating {len(df_ranked)} kbars stock code data for {max_update_range} days...")
    for c in tqdm(df_ranked["code"]):
        logger.debug(f"Updating {c} kbars stock code data...")
        retriever.update_kbars(str(c), d, max_update_range)
        
    rsi = RSI(retriever)
    volume = Volume(retriever)
    logger.info(f"Analyzing {len(df_ranked)} stock codes information...")
    for c in tqdm(df_ranked["code"]):
        rsi.update(
            str(c),
            rsi_retrieve_order.long_term_range,
            rsi_retrieve_order.short_term_range,
        )
        volume.update(
            str(c),
            volume_retrieve_order.long_term_range,
            volume_retrieve_order.short_term_range,
        )
        
    logger.info(f"Reporting results for {len(df_ranked)} target stock codes...")
    volumn_ratios = {}
    for c, n in zip(df_ranked["code"], df_ranked["name"]):
        short_rsi = rsi.get_rsi(str(c), False)
        long_rsi = rsi.get_rsi(str(c), True)
        if short_rsi is not None and long_rsi is not None:
            logger.info(f"{n}: {c} short-term RSI {short_rsi} long-term RSI {long_rsi}")

        near_gc = None
        try:
            near_gc = bool(rsi.near_golden_cross(str(c)))
            if near_gc:
                logger.info(f"{n}: {c} is near golden cross.")
        except ValueError as e:
            logger.error(f"Error occurred while checking golden cross for {c}: {e}")

        try:
            volumn_ratios[str(c)] = volume.calculate_volume_ratio(
                str(c),
                volume_retrieve_order.long_term_range,
                volume_retrieve_order.short_term_range,
            )
            if volumn_ratios[str(c)] is not None:
                logger.info(f"{n}: {c} volume ratio {volumn_ratios[str(c)]}")
        except ValueError as e:
            logger.error(f"Error occurred while calculating volume ratio for {c}: {e}")

    df_ranked["Short RSI"] = df_ranked["code"].astype(str).map(rsi.short_rsi_dict)
    df_ranked["Long RSI"] = df_ranked["code"].astype(str).map(rsi.long_rsi_dict)
    df_ranked["Volume Ratio"] = df_ranked["code"].astype(str).map(volumn_ratios)
    df_ranked.to_excel(f"{analysis_date}_精選股票名單.xlsx", index=False)  


def ranking(fundamentals_report: str) -> pd.DataFrame | None:
    if fundamentals_report is None:
        logger.error("Fundamentals report file path is required for ranking.")
        return None

    try:
        df = pd.read_excel(fundamentals_report)
    except Exception as e:
        logger.error(f"Failed to read fundamentals report: {e}")
        return

    df["ROE (%)"] = pd.to_numeric(df["ROE (%)"], errors="coerce")
    df["ROIC (%)"] = pd.to_numeric(df["ROIC (%)"], errors="coerce")
    df["eps"] = pd.to_numeric(df["eps"], errors="coerce")

    df_ranked = df.sort_values(
        by=["ROIC (%)", "ROE (%)", "eps"], 
        ascending=False
    )
    return df_ranked


def run_fundamentals_report(
    file_income: str,
    file_balance: str,
    output_filename: str,
) -> None:
    logger.info("Starting fundamentals report generation...")
    income_path = Path(file_income)
    balance_path = Path(file_balance)

    df_inc = read_csv_auto_encoding(income_path)
    df_bal = read_csv_auto_encoding(balance_path)

    df_inc.columns = df_inc.columns.str.strip()
    df_bal.columns = df_bal.columns.str.strip()

    inc_clean = pd.DataFrame()
    inc_clean["code"] = df_inc["公司代號"].astype(str).str.strip()
    inc_clean["name"] = df_inc["公司名稱"].astype(str).str.strip()
    inc_clean["eps"] = to_num(df_inc["基本每股盈餘（元）"])
    inc_clean["operating_income"] = to_num(df_inc["營業利益（損失）"])
    inc_clean["pretax_income"] = to_num(df_inc["稅前淨利（淨損）"])
    inc_clean["tax_expense"] = to_num(df_inc["所得稅費用（利益）"])
    inc_clean["net_income_parent"] = to_num(df_inc["淨利（淨損）歸屬於母公司業主"])

    bal_clean = pd.DataFrame()
    bal_clean["code"] = df_bal["公司代號"].astype(str).str.strip()
    bal_clean["total_assets"] = to_num(df_bal["資產總計"])
    bal_clean["current_liabilities"] = to_num(df_bal["流動負債"])
    bal_clean["equity_parent"] = to_num(df_bal["歸屬於母公司業主之權益合計"])

    df_financial = pd.merge(inc_clean, bal_clean, on="code", how="inner")

    df_financial["ROE (%)"] = np.where(
        df_financial["equity_parent"] != 0,
        (df_financial["net_income_parent"] / df_financial["equity_parent"]) * 100,
        np.nan,
    )

    tax_rate = np.where(
        df_financial["pretax_income"] > 0,
        df_financial["tax_expense"] / df_financial["pretax_income"],
        0,
    )
    tax_rate = np.clip(tax_rate, 0, 0.5)

    nopat = df_financial["operating_income"] * (1 - tax_rate)
    ic = df_financial["total_assets"] - df_financial["current_liabilities"]
    df_financial["ROIC (%)"] = np.where(
        ic > 0,
        (nopat / ic) * 100,
        np.nan,
    )

    output_df = df_financial[["code", "name", "eps", "ROE (%)", "ROIC (%)"]].copy()
    output_df.to_excel(output_filename, index=False)

    logger.info(f"Saved fundamentals report to {output_filename}")
    print(f"\n🎉 基本面報表已匯出：{output_filename}")
    print(f"共產生 {len(output_df)} 筆股票資料。")


class ArgumentManager:
    def __init__(self) -> None:
        self.parser = argparse.ArgumentParser(
            description="Stock analyzer CLI: choose analysis or financial merge mode."
        )
        self.subparsers = self.parser.add_subparsers(dest="command", required=True)
        
    def parse_args(self) -> argparse.Namespace:
        self.analyze_parser()
        self.rank_parser()
        self.fundamentals_parser()
        return self.parser.parse_args()

    def analyze_parser(self):
        command = "analyze"
        analyze_parser = self.subparsers.add_parser(
            command, 
            help="Run stock analysis and output technical report."
        )
        analyze_parser.add_argument(
            "--fundamentals_report",
            default=None,
            help="Path to the fundamentals report Excel file.",
        )
        analyze_parser.add_argument(
            "--date",
            type=lambda s: datetime.datetime.strptime(s, "%Y%m%d").date(),
            default=None,
            help="Optional date for analysis in YYYYMMDD format. Defaults to today.",
        )
        analyze_parser.add_argument(
            "--num",
            type=int,
            default=50,
            help="Number of top stocks to analyze. Defaults to 50.",
        )
        
    def rank_parser(self):
        command = "rank"
        rank_parser = self.subparsers.add_parser(
            command, 
            help="Run stock ranking and output technical report."
        )
        rank_parser.add_argument(
            "--fundamentals_report",
            default=None,
            help="Path to the fundamentals report Excel file.",
        )

    def fundamentals_parser(self) -> argparse.ArgumentParser:    
        command = "fundamentals"
        fundamentals_parser = self.subparsers.add_parser(
            command,
            help="Compute eps, ROE and ROIC from income and balance sheet CSVs.",
        )
        fundamentals_parser.add_argument("--income", required=True, help="Path to income statement CSV.")
        fundamentals_parser.add_argument("--balance", required=True, help="Path to balance sheet CSV.")
        fundamentals_parser.add_argument(
            "--output",
            default="fundamentals_report.xlsx",
            help="Output filename for the fundamentals report.",
        )


def main() -> None:
    args = ArgumentManager().parse_args()

    if args.command == "analyze":
        try:
            df_ranked = ranking(args.fundamentals_report)
        except Exception as e:
            logger.error(f"An error occurred during ranking: {e}")
        
        df_ranked = df_ranked[df_ranked["eps"] >= 0]
        df_ranked = df_ranked.head(args.num)

        key_path = Path(__file__).parent.parent.joinpath("api_key.yaml")
        with key_path.open("r", encoding="utf-8") as file:
            key = yaml.load(file, yaml.SafeLoader)

        api = sj.Shioaji()
        accounts = api.login(
            key["SecondKey"]["api_key"],
            key["SecondKey"]["secret_key"],
        )
        usage = api.usage()
        logger.info(
            f"已用 {usage.bytes / 1024 / 1024:.2f} MB / "
            f"上限 {usage.limit_bytes / 1024 / 1024:.0f} MB / "
            f"剩餘 {usage.remaining_bytes / 1024 / 1024:.2f} MB"
        )
        try:
            run_stock_analyze(api, args.date, df_ranked)
        except Exception as e:
            logger.error(f"An error occurred during analysis: {e}")
        finally:
            api.logout()
    elif args.command == "rank":
        try:
            df_ranked = ranking(args.fundamentals_report)
        except Exception as e:
            logger.error(f"An error occurred during ranking: {e}")
        
        output_filename = f"ranked_stocks_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
        output_path = Path(__file__).parent.joinpath(output_filename)
        try:
            df_ranked.to_excel(output_path, index=False)
            logger.info(f"Saved ranked stocks report to {output_path}")
        except Exception as e:
            logger.error(f"Failed to write ranked stocks report: {e}")
    
    elif args.command == "fundamentals":
        try:
            run_fundamentals_report(
                args.income,
                args.balance,
                args.output,
            )
        except Exception as e:
            logger.error(f"An error occurred during fundamentals report: {e}")


if __name__ == "__main__":
    main()
