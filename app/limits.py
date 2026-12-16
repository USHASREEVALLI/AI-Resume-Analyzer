"""Simple in-memory daily limits so one visitor (or a bot) cannot burn the free API quota.
Resets every UTC day and whenever the server restarts. Fine for a single free-tier instance."""
import os
import threading
import time
from collections import defaultdict


class DailyLimiter:
    def __init__(self):
        self.per_ip = int(os.environ.get("DAILY_LIMIT_PER_IP", "5"))
        self.global_cap = int(os.environ.get("GLOBAL_DAILY_LIMIT", "150"))
        self._lock = threading.Lock()
        self._day = self._today()
        self._ip = defaultdict(int)
        self._total = 0

    @staticmethod
    def _today():
        return time.strftime("%Y-%m-%d", time.gmtime())

    def _roll(self):
        if self._today() != self._day:
            self._day, self._ip, self._total = self._today(), defaultdict(int), 0

    def reserve(self, ip: str):
        """Returns (ok, message, remaining_for_this_ip)."""
        with self._lock:
            self._roll()
            if self._total >= self.global_cap:
                return False, "The site has reached its free daily limit. Please try again tomorrow.", 0
            if self._ip[ip] >= self.per_ip:
                return False, f"You have used your {self.per_ip} free analyses for today. Come back tomorrow.", 0
            self._ip[ip] += 1
            self._total += 1
            return True, "", self.per_ip - self._ip[ip]

    def refund(self, ip: str):
        with self._lock:
            self._roll()
            if self._ip[ip] > 0:
                self._ip[ip] -= 1
                self._total = max(0, self._total - 1)


limiter = DailyLimiter()
