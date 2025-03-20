import yaml
import shioaji as sj
import logging
from pathlib import Path
from tqdm import tqdm

from src import utils, retriever, parser

FORMAT = "%(asctime)s %(levelname)s: %(message)s"
logging.basicConfig(
    filename="main.log",
    encoding="utf-8",
    filemode="w",
    level=logging.INFO,
    format=FORMAT,
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)


def main():
    url_twse = "https://www.twse.com.tw/exchangeReport/MI_INDEX?type=ALL&date=20240301&response=json"
    codes = utils.get_stock_codes_from_url(url_twse)

    date = "2025-03-20"

    config_path = Path(__file__).parent.joinpath("config.yaml")
    with config_path.open("r") as file:
        config = yaml.load(file, yaml.SafeLoader)

    api = sj.Shioaji()
    accounts = api.login(config["first_key"], config["secret_key"])

    tracer = retriever.Tracer(api)
    tracer.add([code for code in codes if len(code.code) <= 4])
    tracer.update_days(date, 14)

    period = 14

    p = parser.RSI(tracer)
    for code in codes:
        if len(code.code) > 4:
            continue

        logger.debug(f"Parse {code.code} {code.name}")
        if (
            p.momentum_strength_confirmation(code.code, period)
            == parser.MomentumStrengthConfirmation.POTENTIAL_BUYING_OPPORTUNITY
            and p.overbought_oversold_strategy(code.code, period)
            == parser.OverboughtOversoldStrategy.OTHERS
        ):
            logger.info(f"Match case: {code.code} {code.name}")

    api.logout()


if __name__ == "__main__":
    main()
