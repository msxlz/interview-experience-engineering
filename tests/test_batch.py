"""在临时目录检查来源模板和转写状态，无需登录或外部服务。"""

import os
import shutil
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import batch


class BatchTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        shutil.copyfile(ROOT / "来源.example.json", self.folder / "来源.json")
        self.works = batch.read_sources(self.folder)

    def test_example(self):
        self.assertEqual([work["kind"] for work in self.works], ["video", "note", "note"])
        self.assertEqual(len(self.works[2]["local_files"]), self.works[2]["expected_files"])
        self.assertIsNone(batch.status(self.folder, self.works)[0]["transcription"]["expected_segments"])

    @patch.dict(os.environ, ASR_MODEL="another-model")
    def test_status_uses_recorded_model(self):
        work_id = self.works[0]["id"]
        out = self.folder / "转写文本"
        plan = out / f"{work_id}.转写计划.json"
        batch.write_json(plan, {"model": "custom-Asr.v2", "segments": 2})
        success = '{"segment":1,"status":"success"}\n'
        failed = '{"segment":2,"status":"failed"}\n'
        (out / f"{work_id}.CUSTOM-ASR.V2.无热词.jsonl").write_text(success * 2 + failed, encoding="utf-8")
        state = batch.status(self.folder, self.works)[0]["transcription"]
        self.assertEqual((state["successful_segments"], state["expected_segments"]), (1, 2))

    def test_legacy_plan(self):
        work_id = self.works[0]["id"]
        out = self.folder / "转写文本"
        batch.write_json(out / f"{work_id}.转写计划.json", {"segments": 1})
        (out / f"{work_id}.GLM-ASR-2512.无热词.jsonl").write_text(
            '{"segment":1,"status":"success"}\n', encoding="utf-8"
        )
        self.assertEqual(batch.status(self.folder, self.works)[0]["transcription"]["successful_segments"], 1)
