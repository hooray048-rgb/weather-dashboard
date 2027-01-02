from unittest import TestCase
from unittest.mock import patch

import httpx

from services import warnings as w


class Pages(TestCase):
    def setUp(self):
        self.now = w.stamp('202701021656')
        self.calls = []
        self.enterContext(patch.object(w, '_closed_days', {}))
        self.enterContext(patch.object(w.service.budget, 'reserve'))

    def run_fetch(self, mode='normal'):
        def respond(request):
            params = request.url.params
            date = params['fromTmFc']
            self.assertEqual(date, params['toTmFc'])
            page = int(params['pageNo'])
            self.calls.append((date,page))
            row = dict(tmFc=date+'1200',tmSeq=1 if mode=='repeat' else page)
            body = dict(totalCount=2,pageNo=page,items={'item':[row]})
            if mode=='changed' and page==2:
                body['totalCount']=3
            if mode=='limit':
                body['totalCount']=31
            if mode=='empty':
                body=dict(totalCount=0,items='')
            return httpx.Response(200,json={'response':{'header':{'resultCode':'00'},'body':body}})
        with httpx.Client(transport=httpx.MockTransport(respond)) as client:
            return w.fetch(client,'mock',w.CODES,self.now)

    def test_new_year_and_cache(self):
        self.assertEqual(len(self.run_fetch()),14)
        self.assertEqual(self.calls[-1],('20261227',2))
        self.assertEqual(len(self.run_fetch()),14)
        self.assertEqual(len(self.calls),16)

    def test_anomalies(self):
        for mode,reason in [('repeat','repeat_page'),('changed','count_changed'),('limit','page_limit')]:
            with self.subTest(mode=mode), self.assertRaisesRegex(w.Failure,reason):
                self.run_fetch(mode)

    def test_empty(self):
        self.assertEqual(self.run_fetch('empty'),[])

    def test_excess_rows_preserve_release(self):
        base = dict(tmFc='202701021000',tmSeq=1,areaCode='L1100400',warnVar=8,
                    warnStress=1,command=1,startTime='202701021000')
        end = dict(base,tmFc='202701021200',tmSeq=2,command=2,endTime='202701021200')
        for terminal in ('03','00'):
            def respond(req):
                page = int(req.url.params['pageNo'])
                code = '00' if page == 1 else terminal
                body = dict(pageNo=page,totalCount=1,items={'item':[base,base,end]} if page==1 else '')
                return httpx.Response(200,json={'response':{'header':{'resultCode':code},'body':body}})
            notes = []
            with httpx.Client(transport=httpx.MockTransport(respond)) as client:
                rows = w._pages(client,'mock',w.CODES,self.now,iter(range(2)),'20270102',notes=notes)
            self.assertEqual(rows,[base,end])
            self.assertEqual(notes,[dict(day='20270102',reported=1,received=3,unique=2)])
            self.assertEqual(w.events(rows,self.now)[0],[])

    def test_excess_without_end_never_accepted(self):
        def respond(req):
            body = dict(totalCount=1,items={'item':[{'tmSeq':1},{'tmSeq':2}]})
            return httpx.Response(200,json={'response':{'header':{'resultCode':'00'},'body':body}})
        with httpx.Client(transport=httpx.MockTransport(respond)) as client:
            for limit,reason in [(1,'page_limit'),(2,'repeat_page')]:
                with self.assertRaisesRegex(w.Failure,reason):
                    w._pages(client,'mock',w.CODES,self.now,iter(range(limit)),'20270102')
