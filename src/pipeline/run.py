"""분석 파이프라인: 수집 → 가명 처리 → 전처리 → 군집 생성 → 점수 → 출력.

단계마다 산출물을 <root>/<run_id>/<단계>/에 저장한다. 끝난 단계에는 _done.json이 있고, 다시 실행하면 건너뛴다.
단계 폴더는 임시 폴더에서 다 만든 뒤 이름을 바꿔 공개하므로, 중간에 끊긴 단계는 남지 않고 처음부터 다시 실행된다.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Callable

from src.detector import Params

from . import stages

REPO = Path(__file__).resolve().parents[2]
DONE = "_done.json"

STAGES: dict[str, tuple[str, Callable]] = {
    "collect": ("01_collect", stages.collect),
    "pseudonymize": ("02_pseudonymize", stages.pseudonymize),
    "preprocess": ("03_preprocess", stages.preprocess),
    "cluster": ("04_cluster", stages.cluster),
    "score": ("05_score", stages.score),
    "output": ("06_output", stages.output),
}


@dataclass
class PipelineConfig:
    source: str = "synthetic"  # synthetic: 합성 데이터, collected: 이미 수집한 폴더, youtube: 수집기 실행
    # synthetic
    synthetic: dict = field(default_factory=dict)  # src.synthetic.Config에 넘길 값 (seed, n_videos 등)
    # collected
    input_dir: str | None = None  # videos/channels/comments.parquet과 manifest.json이 있는 폴더
    # youtube (키는 환경 변수로만 준다)
    master: str | None = None
    shard: str | None = None
    budget_file: str = "data/budgets/project_vidi.json"
    daily_budget: int = 8000
    # 탐지·출력
    params: Params = field(default_factory=Params)
    top: int = 30  # 증거 JSON을 만들 상위 후보 수
    products: str = str(REPO / "resources/product_dict.json")
    laws: str = str(REPO / "resources/related_laws.json")

    def __post_init__(self) -> None:
        if self.source not in {"synthetic", "collected", "youtube"}:
            raise ValueError("source는 synthetic, collected, youtube 중 하나입니다")
        if self.source == "collected" and not self.input_dir:
            raise ValueError("source가 collected이면 input_dir이 필요합니다")
        if self.source == "youtube" and not (self.master and self.shard):
            raise ValueError("source가 youtube이면 master와 shard가 필요합니다")

    def snapshot(self) -> dict:
        """실행 결과를 바꾸는 설정. 경로 대신 내용의 해시를 남긴다. 예산은 결과를 바꾸지 않으므로 뺀다."""
        data = json.loads(json.dumps(asdict(self), default=str))
        for name in ("budget_file", "daily_budget", "input_dir"):
            del data[name]
        for name in ("products", "laws", "master"):
            data[name] = sha256(Path(data[name])) if data[name] else None
        if self.source == "collected":
            data["input"] = sha256(Path(self.input_dir) / "manifest.json")
        if data["synthetic"].get("pseudonym_key") is not None:
            data["synthetic"]["pseudonym_key"] = True  # 키는 남기지 않는다. 키를 바꾸면 pseudonym_key_version도 바꾼다
        return data


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path: Path, value) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


class PipelineRun:
    def __init__(self, run_id: str, config: PipelineConfig | None = None, root: str | Path = "data/runs"):
        if not re.fullmatch(r"run_\d{8}T\d{6}Z", run_id):
            raise ValueError("run_id 형식은 run_YYYYMMDDTHHMMSSZ입니다")
        self.run_id = run_id
        self.config = config or PipelineConfig()
        self.dir = Path(root) / run_id
        self.dir.mkdir(mode=0o700, parents=True, exist_ok=True)  # 댓글 원문이 있어 다른 계정이 못 읽게 한다
        self._check_config()

    def _check_config(self) -> None:
        """같은 run_id를 다른 설정으로 이어서 돌리면 단계마다 기준이 달라지므로 막는다."""
        path, now = self.dir / "run.json", self.config.snapshot()
        if not path.exists():
            write_json(path, {"run_id": self.run_id, "config": now})
            return
        before = read_json(path)["config"]
        changed = sorted(k for k in before.keys() | now.keys() if before.get(k) != now.get(k))
        if changed:
            raise ValueError(f"{self.run_id}을 시작할 때와 설정이 다릅니다: {', '.join(changed)}. 새 run_id를 쓰세요")

    def path(self, stage: str) -> Path:
        return self.dir / STAGES[stage][0]

    def is_done(self, stage: str) -> bool:
        return (self.path(stage) / DONE).exists()

    def verify(self, stage: str) -> dict:
        folder = self.path(stage)
        done = read_json(folder / DONE)
        for name, digest in done["files"].items():
            file = folder / name
            if not file.exists() or sha256(file) != digest:
                raise ValueError(f"{stage} 단계의 {name}이 저장할 때와 다릅니다. 새 run_id로 다시 실행하세요")
        return done

    def stage(self, name: str) -> dict:
        """단계 하나를 실행하고 요약을 돌려준다. 이미 끝난 단계는 파일만 확인하고 건너뛴다."""
        self._check_config()  # 노트북은 객체 하나를 계속 쓰므로 그사이 설정이나 파일이 바뀌었을 수 있다
        if self.is_done(name):
            done = self.verify(name)
            print(f"[건너뜀] {name}: {done['summary']}")
            return done["summary"]
        order = list(STAGES)
        for previous in order[: order.index(name)]:
            if not self.is_done(previous):
                raise RuntimeError(f"{previous} 단계를 먼저 실행하세요")
            self.verify(previous)

        temporary = self.dir / f".partial-{STAGES[name][0]}"
        if temporary.exists():
            shutil.rmtree(temporary)  # 지난 실행이 끊기며 남긴 미완성 산출물
        temporary.mkdir()
        summary = STAGES[name][1](self, temporary)
        files = {str(f.relative_to(temporary)): sha256(f) for f in sorted(temporary.rglob("*")) if f.is_file()}
        write_json(
            temporary / DONE,
            {"stage": name, "finished_at": datetime.now(UTC).isoformat(timespec="seconds"), "summary": summary, "files": files},
        )
        temporary.rename(self.path(name))
        print(f"[완료] {name}: {summary}")
        return summary

    def run(self) -> Path:
        """처음부터 끝까지 실행한다. 끝난 단계는 건너뛴다."""
        for name in STAGES:
            self.stage(name)
        return self.path("output")
