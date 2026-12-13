"""Distribute concurrent requests across credentials for the same endpoint."""
from math import ceil
import re
from threading import Condition
from time import monotonic


def parse_keys(value):
    return tuple(dict.fromkeys(re.findall(r'[^,\s，]+',value or '')))


def batch_budget(papers,questions):
    return max(1,ceil(papers*questions*2.5))


def concurrency(keys,override=0):
    return min(64,max(1,override or 8*max(1,keys)))


class ApiKeyPool:
    def __init__(self,keys,*,cooldown=10,limit_per_key=8,clock=monotonic):
        self.keys=tuple(dict.fromkeys(keys))
        self.cooldown=cooldown
        self.limit_per_key=limit_per_key
        self.clock=clock
        self.condition=Condition()
        self.active={key:0 for key in self.keys}
        self.until={key:0 for key in self.keys}
        self.failures={key:0 for key in self.keys}
        self.cursor=0

    def acquire(self,excluded=(),*,wait=False):
        with self.condition:
            candidates=[key for key in self.keys if key not in excluded]
            while candidates:
                now=self.clock()
                ordered=self.keys[self.cursor:]+self.keys[:self.cursor]
                healthy=[key for key in ordered if key in candidates and self.until[key]<=now
                         and self.active[key]<self.limit_per_key]
                if healthy:
                    key=min(healthy,key=self.active.__getitem__)
                    self.active[key]+=1
                    self.cursor=(self.keys.index(key)+1)%len(self.keys)
                    return key
                if not wait:break
                deadlines=[self.until[k]-now for k in candidates if self.until[k]>now]
                self.condition.wait(min(deadlines,default=None))
            return None

    def release(self,key,status=None):
        with self.condition:
            self.active[key]-=1
            server_error=isinstance(status,int) and 500<=status<=599
            self.failures[key]=self.failures[key]+1 if server_error else 0
            unhealthy=status==429 or self.failures[key]>=2
            if unhealthy:
                self.until[key]=self.clock()+self.cooldown
                self.failures[key]=0
            self.condition.notify_all()
            return unhealthy

    def summary(self):
        with self.condition:
            return sum(self.active.values()),sum(deadline>self.clock() for deadline in self.until.values())
