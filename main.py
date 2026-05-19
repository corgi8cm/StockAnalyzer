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
from src.parser import RSI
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
    
    retrieve_order = RetrieveOrder(
        max_update_range=20,
        long_term_range=14,
        short_term_range=6
    )

    retriever = Retriever(api)
    d = datetime.date.today()
    logger.info(f"Updating {len(target_codes)} kbars stock code data for {retrieve_order.max_update_range} days...")
    update_list: List[utils.CodeInfo] = []
    
    # for c in tqdm(target_codes):
    #     if c.code == "9136":
    #         retriever.update_kbars(c.code, d, retrieve_order.max_update_range)
    #         update_list.append(c)
    
    # rsi = RSI(retriever)
    # logger.info(f"Analyzing stock codes information...")
    # for c in tqdm(update_list):
    #     rsi.update(
    #         c.code, 
    #         retrieve_order.long_term_range, 
    #         retrieve_order.short_term_range
    #     )
    
    for c in tqdm(target_codes):
        try:
            if retriever.update_kbars(c.code, d, retrieve_order.max_update_range):
                update_list.append(c)
        except Exception as e:
            logger.error(f"Error occurred while updating RSI for {c.code}: {e}")
            continue

    rsi = RSI(retriever)
    logger.info(f"Analyzing stock codes information...")
    update_list: List[utils.CodeInfo] = []
    for c in tqdm(update_list):
        try:
            if rsi.update(
                c.code, 
                retrieve_order.long_term_range, 
                retrieve_order.short_term_range
            ):
                update_list.append(c)
        except Exception as e:
            logger.error(f"Error occurred while updating RSI for {c.code}: {e}")
            continue
    
    logger.info(f"Reporting results...")
    for c in tqdm(update_list):
        if not rsi.near_golden_cross(c.code):
            continue
        logger.info(f"{c.name}: {c.code} is near golden cross.")
        if not rsi.get_rsi(c.code, False) > 30 or not rsi.get_rsi(c.code, True) > 30:
            continue
        logger.info(f"{c.name}: {c.code} short-term and long-term RSI are both above 30.")
        if not rsi.get_rsi(c.code, False) < 50 or not rsi.get_rsi(c.code, True) < 50:
            continue
        logger.info(f"{c.name}: {c.code} short-term and long-term RSI are both under 50.")
        
        logger.info(f"{c.name}: {c.code} has potential golden cross with short-term RSI {rsi.get_rsi(c.code, False)} and long-term RSI {rsi.get_rsi(c.code, True)}")

    


if __name__ == "__main__":
    key_path = Path(__file__).parent.parent.joinpath("api_key.yaml")
    with key_path.open("r") as file:
        key = yaml.load(file, yaml.SafeLoader)

    api = sj.Shioaji()
    accounts = api.login(
        key["SecondKey"]["api_key"], 
        key["SecondKey"]["secret_key"]
    )

    try:
        main(api)
    except Exception as e:
        logger.error(f"An error occurred: {e}")
    finally:
        api.logout()
