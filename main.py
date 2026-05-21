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
    for c in tqdm(report_list):
        short_rsi = rsi.get_rsi(c.code, False)
        long_rsi = rsi.get_rsi(c.code, True)
        if short_rsi > 30 and long_rsi > 30:
            if short_rsi < 50 and long_rsi < 50:
                logger.info(f"{c.name}: {c.code} short-term and long-term RSI are both under 50 and above 30.")
        try:
            if rsi.near_golden_cross(c.code):
                logger.info(f"{c.name}: {c.code} is near golden cross.")
        except ValueError as e:
            logger.error(f"Error occurred while checking golden cross for {c.code}: {e}")
        
        try:
            volume_ratio = volume.calculate_volume_ratio(
                c.code, 
                volume_retrieve_order.long_term_range, 
                volume_retrieve_order.short_term_range
            )
            if volume_ratio > 1.2:
                logger.info(f"{c.name}: {c.code} has volume surge with volume ratio {volume_ratio} > 1.2")
        except ValueError as e:
            logger.error(f"Error occurred while calculating volume ratio for {c.code}: {e}")
        
        # logger.info(f"{c.name}: {c.code} has potential golden cross with short-term RSI {rsi.get_rsi(c.code, False)} and long-term RSI {rsi.get_rsi(c.code, True)}")

    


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
