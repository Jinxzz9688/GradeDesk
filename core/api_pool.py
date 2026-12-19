"""Distribute concurrent requests across credentials for the same endpoint."""
from math import ceil
import re
from threading import Condition
from time import monotonic


def parse_keys(value):
    return tuple(dict.fromkeys(re.findall(r'[^,\s，]+',value or '')))


def batch_budget(papers,questions):
    return max(1,ceil(papers*questions*2.5))


def route_batch_budget(papers,questions,*,mode='fast',has_reviewer=False,has_tie_breaker=False,disable_review=False):
    p=max(1,int(papers or 1))
    q=max(1,int(questions or 1))
    # First pass needs at least 2 calls per paper when subjective questions trigger READ_PROMPT + GRADE_PROMPT.
    per_paper=max(3,ceil(q*1.6)+1)
    if not disable_review:
        if mode=='precise':
            if has_reviewer:
                per_paper+=max(3,ceil(q*1.6)+1)
            if has_tie_breaker:
                per_paper+=max(2,ceil(q*1.1)+1)
            per_paper=max(per_paper,10)
        else:
            per_paper+=max(2,ceil(q*1.1)+1)
    baseline=max(2*p,ceil(p*q*1.6)) if disable_review else batch_budget(p,q)
    return max(baseline,p*per_paper)


def parse_parallel_limit(raw):
    text=str(raw if raw is not None else '').strip()
    if text in ('','0','自动','auto','AUTO'):
        return 0
    try:
        val=int(text)
        return 0 if val<=0 else val
    except (TypeError,ValueError):
        return 0


def concurrency(keys,override=0):
    return min(64,max(1,parse_parallel_limit(override) or 8*max(1,keys)))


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
