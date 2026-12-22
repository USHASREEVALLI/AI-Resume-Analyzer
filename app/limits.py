# Copyright (c) 2026 Ushasreevalli G. All rights reserved.
# Viewing only. No copying, modification or reuse without written permission. See LICENSE.
"""Simple in-memory daily limits so one visitor (or a bot) cannot burn the free API quota.
Resets every UTC day and whenever the server restarts. Fine for a single free-tier instance."""
import os
import threading
import time
from collections import defaultdict


class DailyLimiter:
    def __init__(self):
        self.per_ip = int(os.environ.get("DAILY_LIMIT_PER_IP", "5"))
        self.caps = {
            "analyze": (self.per_ip, int(os.environ.get("GLOBAL_DAILY_LIMIT", "150"))),
            "generate": (int(os.environ.get("DAILY_GENERATE_PER_IP", "10")),
                         int(os.environ.get("GLOBAL_GENERATE_LIMIT", "300"))),
        }
        self._lock = threading.Lock()
        self._day = self._today()
        self._ip = defaultdict(int)
        self._total = defaultdict(int)

    @staticmethod
    def _today():
        return time.strftime("%Y-%m-%d", time.gmtime())

    def _roll(self):
        if self._today() != self._day:
            self._day, self._ip, self._total = self._today(), defaultdict(int), defaultdict(int)

    def reserve(self, ip: str, bucket: str = "analyze"):
        """Returns (ok, message, remaining_for_this_ip)."""
        per_ip, global_cap = self.caps[bucket]
        what = "analyses" if bucket == "analyze" else "resume builds"
        with self._lock:
            self._roll()
            if self._total[bucket] >= global_cap:
                return False, "The site has reached its free daily limit. Please try again tomorrow.", 0
            if self._ip[(bucket, ip)] >= per_ip:
                return False, f"You have used your {per_ip} free {what} for today. Come back tomorrow.", 0
            self._ip[(bucket, ip)] += 1
            self._total[bucket] += 1
            return True, "", per_ip - self._ip[(bucket, ip)]

    def refund(self, ip: str, bucket: str = "analyze"):
        with self._lock:
            self._roll()
            if self._ip[(bucket, ip)] > 0:
                self._ip[(bucket, ip)] -= 1
                self._total[bucket] = max(0, self._total[bucket] - 1)


limiter = DailyLimiter()
