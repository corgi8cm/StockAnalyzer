import yaml
import shioaji as sj
import logging
import logging.config
import datetime
import json
import pdb

from typing import List, Dict, Tuple
from pathlib import Path
from tqdm import tqdm

from src.retriever import Retriever, RetrieveOrder
from src.parser import RSI, Volume
from src import utils
from openpyxl import Workbook

# 加载日志配置
logging_config_path = Path(__file__).parent.joinpath("logging_config.json")
with logging_config_path.open("r") as file:
    logging_config = json.load(file)

logging.config.dictConfig(logging_config)
logger = logging.getLogger(__name__)


def code_len_4(c: utils.CodeInfo) -> bool:
    return len(c.code) == 4


def main(api: sj.Shioaji):
    url_twse = "https://www.twse.com.tw/exchangeReport/MI_INDEX?type=ALL&date=20240301&response=json"
    codes = utils.get_stock_codes_from_url(url_twse)

    f = utils.Filter()
    f.register_logic(code_len_4)   
    target_codes = f.filter(codes)
    
    rsi_retrieve_order = RetrieveOrder(
        max_update_range=20,
        long_term_range=14,
        short_term_range=6
    )
    volume_retrieve_order = RetrieveOrder(
        max_update_range=10,
        long_term_range=5,
        short_term_range=1
    )
    max_update_range = max(
        rsi_retrieve_order.max_update_range, 
        volume_retrieve_order.max_update_range
    ) 

    retriever = Retriever(api)
    d = datetime.date.today()
    logger.info(f"Updating {len(target_codes)} kbars stock code data for {max_update_range} days...")
    update_list: List[utils.CodeInfo] = []
    
    for c in tqdm(target_codes):
        if retriever.update_kbars(c.code, d, max_update_range):
            update_list.append(c)
        
    rsi = RSI(retriever)
    volume = Volume(retriever)
    logger.info(f"Analyzing {len(update_list)} stock codes information...")
    report_list: List[utils.CodeInfo] = []
    for c in tqdm(update_list):
        rsi_update_success = rsi.update(
            c.code, 
            rsi_retrieve_order.long_term_range, 
            rsi_retrieve_order.short_term_range
        )
        volume_update_success = volume.update(
            c.code,
            volume_retrieve_order.long_term_range,
            volume_retrieve_order.short_term_range
        )
        if rsi_update_success and volume_update_success:
            report_list.append(c)
        
    logger.info(f"Reporting results for {len(report_list)} target stock codes...")
    results = []
    for c in tqdm(report_list):
        short_rsi = rsi.get_rsi(c.code, False)
        long_rsi = rsi.get_rsi(c.code, True)
        if short_rsi > 30 and long_rsi > 30:
            if short_rsi < 50 and long_rsi < 50:
                logger.info(f"{c.name}: {c.code} short-term and long-term RSI are both under 50 and above 30.")
        near_gc = None
        try:
            near_gc = bool(rsi.near_golden_cross(c.code))
            if near_gc:
                logger.info(f"{c.name}: {c.code} is near golden cross.")
        except ValueError as e:
            logger.error(f"Error occurred while checking golden cross for {c.code}: {e}")
        
        volume_ratio = None
        try:
            volume_ratio = volume.calculate_volume_ratio(
                c.code, 
                volume_retrieve_order.long_term_range, 
                volume_retrieve_order.short_term_range
            )
            if volume_ratio is not None and volume_ratio > 1.2:
                logger.info(f"{c.name}: {c.code} has volume surge with volume ratio {volume_ratio} > 1.2")
        except ValueError as e:
            logger.error(f"Error occurred while calculating volume ratio for {c.code}: {e}")
        # determine conditions
        rsi_flag = (short_rsi > 30 and short_rsi < 50 and long_rsi > 30 and long_rsi < 50)
        near_gc_flag = bool(near_gc) if near_gc is not None else False
        volume_flag = (volume_ratio is not None and volume_ratio > 1.2)
        # only keep stocks matching any condition
        if rsi_flag or near_gc_flag or volume_flag:
            results.append({
                "name": c.name,
                "code": c.code,
                "rsi_30_50": rsi_flag,
                "near_golden_cross": near_gc_flag,
                "volume_ratio_gt_1_2": volume_flag,
            })
        
    # write results to Excel
    try:
        wb = Workbook()
        ws = wb.active
        headers = ["name", "code", "RSI_30_50", "near_golden_cross", "volume_ratio_gt_1.2"]
        ws.append(headers)
        for r in results:
            ws.append([
                r.get("name"),
                r.get("code"),
                r.get("rsi_30_50"),
                r.get("near_golden_cross"),
                r.get("volume_ratio_gt_1_2"),
            ])
        filename = f"report_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
        out_path = Path(__file__).parent.joinpath(filename)
        wb.save(out_path)
        logger.info(f"Saved Excel report to {out_path}")
    except Exception as e:
        logger.error(f"Failed to write Excel report: {e}")
    


if __name__ == "__main__":
    key_path = Path(__file__).parent.parent.joinpath("api_key.yaml")
    with key_path.open("r") as file:
        key = yaml.load(file, yaml.SafeLoader)

    api = sj.Shioaji()
    accounts = api.login(
        key["SecondKey"]["api_key"], 
        key["SecondKey"]["secret_key"]
    )
    usage = api.usage()
    logger.info(f"已用 {usage.bytes / 1024 / 1024:.2f} MB / "
                f"上限 {usage.limit_bytes / 1024 / 1024:.0f} MB / "
                f"剩餘 {usage.remaining_bytes / 1024 / 1024:.2f} MB")
    try:
        main(api)
    except Exception as e:
        logger.error(f"An error occurred: {e}")
    finally:
        api.logout()
