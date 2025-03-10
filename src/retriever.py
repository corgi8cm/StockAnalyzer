import shioaji as sj
from shioaji.data import Ticks


class DataRetriever:
    def __init__(self, api: sj.Shioaji):
        self.api = api

    def get_all_day(self, code: str, date: str) -> Ticks:
        """
        Get the all trade value during the specific date.

        Parameters
        ----------
        code: str
            The stock code.
        date: str
            The date.
        """
        ticks = self.api.ticks(
            contract=self.api.Contracts.Stocks[code],
            date=date,
        )
        return ticks
    
    def get_last_count(self, code: str, date: str, count: int) -> Ticks:
        """
        Get the last trade value of the code in the specific date.

        Parameters
        ----------
        code: str
            The stock code.
        date: str
            The date.
        count: int
            The number of last trade value.

        Returns
        -------
        Ticks:
            The data.
        """
        ticks = self.api.ticks(
            contract=self.api.Contracts.Stocks[code],
            date=date,
            query_type=sj.constant.TicksQueryType.LastCount,
            last_cnt=count,
        )
        return ticks
