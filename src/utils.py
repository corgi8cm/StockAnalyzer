"""Utility functions and helpers for stock analysis."""

from typing import Dict

import pandas as pd

from src.data_processor import DateCalculator
from src.retriever import Retriever


def build_rsi_crossovers(
    df_short: pd.DataFrame,
    df_long: pd.DataFrame,
    close_prices: dict,
) -> pd.DataFrame:
    """Build RSI crossover rows from short-term and long-term RSI sheets."""
    def normalize(df: pd.DataFrame) -> pd.DataFrame:
        df = df.copy()
        df["code"] = df["code"].astype(str)
        df["name"] = df["name"].astype(str)
        date_cols = [col for col in df.columns if col not in ["code", "name"]]
        sorted_cols = sorted(date_cols, key=lambda x: str(x))
        return df[["code", "name"] + sorted_cols]

    df_short = normalize(df_short)
    df_long = normalize(df_long)

    short_indexed = df_short.set_index(["code", "name"])
    long_indexed = df_long.set_index(["code", "name"])

    date_columns = [col for col in df_short.columns if col not in ["code", "name"]]
    if not date_columns:
        return pd.DataFrame(
            columns=[
                "code",
                "name",
                "crossover_date",
                "crossover_type",
                "previous_short_rsi",
                "previous_long_rsi",
                "short_rsi",
                "long_rsi",
                "previous_diff",
                "current_diff",
                "crossover_close_price",
                "previous_crossover_close_price",
                "crossover_close_diff",
                "crossover_close_pct_change",
            ]
        )

    crossover_rows = []
    for code_name, short_row in short_indexed.iterrows():
        if code_name not in long_indexed.index:
            continue

        long_row = long_indexed.loc[code_name]
        prev_short = None
        prev_long = None
        prev_crossover_close = None

        for date in date_columns:
            if date not in short_row.index or date not in long_row.index:
                continue

            curr_short = short_row[date]
            curr_long = long_row[date]
            if pd.isna(curr_short) or pd.isna(curr_long):
                continue

            if prev_short is not None and prev_long is not None:
                previous_diff = prev_short - prev_long
                current_diff = curr_short - curr_long

                if previous_diff < 0 and current_diff >= 0:
                    crossover_type = "Golden Cross"
                elif previous_diff > 0 and current_diff <= 0:
                    crossover_type = "Death Cross"
                else:
                    crossover_type = None

                if crossover_type is not None:
                    crossover_close_price = close_prices.get(code_name[0], {}).get(date)
                    previous_close = prev_crossover_close
                    close_diff = None
                    close_pct_change = None
                    if crossover_close_price is not None and previous_close is not None:
                        close_diff = round(crossover_close_price - previous_close, 2)
                        if previous_close != 0:
                            close_pct_change = round((close_diff / previous_close) * 100, 2)

                    crossover_rows.append({
                        "code": code_name[0],
                        "name": code_name[1],
                        "crossover_date": date,
                        "crossover_type": crossover_type,
                        "previous_short_rsi": round(prev_short, 2),
                        "previous_long_rsi": round(prev_long, 2),
                        "short_rsi": round(curr_short, 2),
                        "long_rsi": round(curr_long, 2),
                        "previous_diff": round(previous_diff, 2),
                        "current_diff": round(current_diff, 2),
                        "crossover_close_price": round(crossover_close_price, 2)
                        if crossover_close_price is not None
                        else "--",
                        "previous_crossover_close_price": round(previous_close, 2)
                        if previous_close is not None
                        else "--",
                        "crossover_close_diff": close_diff if close_diff is not None else "--",
                        "crossover_close_pct_change": close_pct_change
                        if close_pct_change is not None
                        else "--",
                    })

                    if crossover_close_price is not None:
                        prev_crossover_close = crossover_close_price

            prev_short = curr_short
            prev_long = curr_long

    return pd.DataFrame(crossover_rows)


def build_daily_close_map(retriever: Retriever, codes: pd.Series) -> dict[str, dict[str, float]]:
    """Build a lookup map for daily close prices by stock code and date."""
    close_map: dict[str, dict[str, float]] = {}
    for code in codes.astype(str).unique():
        kbar = retriever.kbars.get(str(code))
        if kbar is None:
            continue

        daily_closes: dict[str, float] = {}
        for ts, close in zip(kbar.ts, kbar.Close):
            date_key = DateCalculator.timestamp_to_date(ts).replace("-", "")
            daily_closes[date_key] = close

        if daily_closes:
            close_map[str(code)] = daily_closes
    return close_map
