import csv
import io
import unittest
from contextlib import redirect_stdout

import seek_regression as checks
import seek_sample as sample


def records():
    f = io.StringIO()
    writer = csv.writer(f)
    writer.writerow(sample.COLUMNS)
    for phase in ("before", "after"):
        for line in ("A", "B"):
            for host in ("main", "compat"):
                for kind, count in checks.SCENARIOS.items():
                    if phase == "before" and kind == "warm":
                        continue
                    for i in range(1, count+1):
                        def meter(x):
                            return dict(epoch=8, origin=100, tx=x*3200000, p={key:x*3 if key!="errors" else 0
                                        for key in sample.COUNTERS}, edge={host:dict(bytes_written=x*3100000,
                                                                                     status_206=3*x)})
                        hits = "1"*10 if kind=="warm" else ("0" if kind=="scrub" else "0000101010")
                        frame = dict(previewReads=3, redirects=1, metadataMs=400,
                                     seekMs=[600 if c=="0" else 70 for c in hits],
                                     bufferedBefore=[c=="1" for c in hits], receivedBytes=1800000, browserCanceled=2)
                        writer.writerow(sample.result(phase,line,host,kind,i,frame,meter(1),meter(2)))
    return f.getvalue()


class Regression(unittest.TestCase):
    def test_compare(self):
        data = checks.read(io.StringIO(records()))
        self.assertEqual(len(data),44)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(checks.report(data), [])
            data["after","A","main","ten",1]["waits"] = [9000]*10
            data["after","A","main","ten",2]["waits"] = [9000]*10
            self.assertTrue(checks.report(data))

    def test_fail_closed(self):
        data = records()
        for case in (data.rsplit("\n",2)[0], data+data.splitlines()[1],
                     data.replace("3200000,0,", "3200000,1,",1),
                     data.replace("0000101010", "0100",1)):
            with self.assertRaises(ValueError):
                checks.read(io.StringIO(case))

    def test_no_restart(self):
        with self.assertRaises(ValueError):
            sample.result("after","A","main","ten",1,{},dict(epoch=8),dict(epoch=9))
