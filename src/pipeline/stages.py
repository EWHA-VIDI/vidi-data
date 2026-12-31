"""파이프라인 단계. 각 함수는 앞 단계 폴더를 읽어 out에 쓰고, 화면에 보여도 되는 요약(개수)만 돌려준다."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from src.collection.schema import SCHEMAS, validate_tables
from src.detector import ProductMatcher
from src.detector.detect import build_clusters, prepare, score_clusters
from src.synthetic import Config, generate, load_products
from src.synthetic.generator import save

from .evidence import build_output

if TYPE_CHECKING:
    from .run import PipelineRun

RETENTION = timedelta(days=30)  # docs/data/storage.md
# 폴더 안에 run-manifest.json을 만들지 않는다. S3의 run-manifest.json은 BE 적재를 시작시키는 파일이다(VIDI-101).
SOURCE_MANIFEST = "source_manifest.json"


def collect(run: PipelineRun, out: Path) -> dict:
    """videos/channels/comments.parquet과 수집 manifest를 준비한다."""
    cfg = run.config
    if cfg.source == "synthetic":
        source = out / "synthetic"
        config = Config(**{**cfg.synthetic, "run_id": run.run_id})
        save(generate(load_products(cfg.products), config), source, config)
    elif cfg.source == "collected":
        source = Path(cfg.input_dir)
    else:
        source = _run_collector(run)
    for name in SCHEMAS:
        shutil.copyfile(source / f"{name}.parquet", out / f"{name}.parquet")
    shutil.copyfile(source / "manifest.json", out / SOURCE_MANIFEST)
    manifest = json.loads((out / SOURCE_MANIFEST).read_text(encoding="utf-8"))
    for name, info in manifest.get("files", {}).items():
        if hashlib.sha256((out / name).read_bytes()).hexdigest() != info["sha256"]:
            raise ValueError(f"{name}이 수집 manifest의 체크섬과 다릅니다")
    if cfg.source == "synthetic":
        shutil.copyfile(source / "labels.json", out / "labels.json")  # 평가용 정답. 뒤 단계는 읽지 않는다
        shutil.rmtree(source)
    return {name: pq.read_metadata(out / f"{name}.parquet").num_rows for name in SCHEMAS}


def _run_collector(run: PipelineRun) -> Path:
    """수집기(VIDI-45)를 실행한다. 영상별 체크포인트가 남으므로 다시 실행하면 이어서 수집한다.

    수집기는 S3에 이미 올린 run_id를 다시 받지 않는다. 그래서 수집이 끝난 결과는 단계 폴더 밖에 두고,
    수집 뒤에 단계가 끊기면 그 결과를 그대로 쓴다.
    """
    cfg, repo = run.config, Path(__file__).resolve().parents[2]
    work = run.dir / "checkpoints" / cfg.shard
    finished, target = work.with_name(f"{cfg.shard}-collected"), work.with_name(f"{cfg.shard}-attempt")
    if finished.exists():
        return finished
    if target.exists():
        shutil.rmtree(target)  # 일부만 수집했거나 S3에 올리다 실패한 결과. 체크포인트에서 다시 만든다
    command = [
        sys.executable, "-m", "src.collection",
        "--master", str(Path(cfg.master).resolve()),
        "--shard", cfg.shard,
        "--run-id", run.run_id,
        "--work", str(work.resolve()),
        "--out", str(target.resolve()),
        "--budget-file", str(Path(cfg.budget_file).resolve()),
        "--daily-budget", str(cfg.daily_budget),
    ]  # fmt: skip
    result = subprocess.run(command, cwd=repo, env=os.environ.copy(), capture_output=True, text=True)
    if result.returncode == 2:
        raise RuntimeError("수집이 일부만 끝났습니다. 할당량을 확인하고 이 단계를 다시 실행하면 이어서 수집합니다")
    if result.returncode:
        raise RuntimeError(f"수집기가 중단됐습니다: {result.stderr.strip()}")
    target.rename(finished)
    return finished


def pseudonymize(run: PipelineRun, out: Path) -> dict:
    """가명 처리 확인. ID는 저장 전에 이미 가명이므로 여기서는 원본 ID가 남지 않았는지 검사하고 형식을 맞춘다."""
    source = run.path("collect")
    manifest = json.loads((source / SOURCE_MANIFEST).read_text(encoding="utf-8"))
    if manifest.get("collection_status", "complete") != "complete":
        raise ValueError("일부만 수집한 데이터는 분석하지 않습니다")
    # 가명 ID 형식, 표 사이 참조, 시각 순서를 모두 검사한다
    tables = {name: pq.read_table(source / f"{name}.parquet").cast(schema) for name, schema in SCHEMAS.items()}
    validate_tables(tables)

    collected = [value for table in tables.values() for value in table["collected_at"].to_pylist()]
    if not collected:
        raise ValueError("수집한 행이 없습니다")
    expires_at = min(collected) + RETENTION
    synthetic = is_synthetic(manifest)
    if not synthetic and expires_at <= datetime.now(UTC):
        raise ValueError("보관 기한(30일)이 지난 데이터입니다. 다시 수집하세요")
    for name, table in tables.items():
        pq.write_table(table, out / f"{name}.parquet", compression="zstd")
    info = {
        "source_kind": "synthetic" if synthetic else "youtube",
        "pseudonym_key_version": manifest["pseudonym_key_version"],
        "expires_at": expires_at.isoformat(timespec="seconds").replace("+00:00", "Z"),
    }
    (out / "source.json").write_text(json.dumps(info, indent=2) + "\n", encoding="utf-8")
    return info


def is_synthetic(manifest: dict) -> bool:
    # 합성 생성기(VIDI-52)와 수집기(VIDI-45)의 manifest는 출처를 다른 이름으로 적는다
    return manifest.get("source_kind") == "synthetic" or manifest.get("synthetic") is True


def preprocess(run: PipelineRun, out: Path) -> dict:
    """댓글마다 대표 제품, 가린 문장(틀), 구조 여부를 붙인다."""
    comments = pd.read_parquet(run.path("pseudonymize") / "comments.parquet")
    prepared = prepare(comments, ProductMatcher(run.config.products))
    prepared.to_parquet(out / "comments.parquet", compression="zstd", index=False)
    return {
        "comments": len(prepared),
        "with_product": int(prepared["product_id"].notna().sum()),
        "without_author": int(prepared["author_channel_id"].isna().sum()),
    }


def _read_prepared(run: PipelineRun) -> pd.DataFrame:
    return pd.read_parquet(run.path("preprocess") / "comments.parquet")


def cluster(run: PipelineRun, out: Path) -> dict:
    """같은 제품 댓글을 틀 유사도로 묶는다."""
    comments, params = _read_prepared(run), run.config.params
    clusters = build_clusters(comments, params)
    ids = comments["comment_id"]
    pd.DataFrame(
        {
            "product_id": pd.array([k["product_id"] for k in clusters], dtype="string"),
            "comment_ids": [ids.loc[k["index"]].to_list() for k in clusters],
        }
    ).to_parquet(out / "clusters.parquet", compression="zstd", index=False)
    np.savez_compressed(out / "similarity.npz", **{str(i): k["sim"] for i, k in enumerate(clusters)})
    return {"clusters": len(clusters)}


def score(run: PipelineRun, out: Path) -> dict:
    """군집마다 계정·문장·시간 신호와 점수를 계산하고 점수순으로 번호를 붙인다."""
    comments = _read_prepared(run)
    position = pd.Series(comments.index, index=comments["comment_id"])
    source = run.path("cluster")
    clusters = pd.read_parquet(source / "clusters.parquet")
    with np.load(source / "similarity.npz") as sims:
        loaded = [
            {"product_id": pid, "index": position.loc[list(ids)].to_list(), "sim": sims[str(i)]}
            for i, (pid, ids) in enumerate(zip(clusters["product_id"], clusters["comment_ids"]))
        ]
    videos = pd.read_parquet(run.path("pseudonymize") / "videos.parquet")
    result = score_clusters(loaded, comments, videos, ProductMatcher(run.config.products), run.config.params)
    if result.empty:
        result = pd.DataFrame(columns=["cluster_id"])
        similarity = {}
    else:
        similarity = dict(zip(result["cluster_id"], result.pop("sim")))
    result.to_parquet(out / "candidates.parquet", compression="zstd", index=False)
    np.savez_compressed(out / "similarity.npz", **similarity)
    return {"candidates": len(result)}


def output(run: PipelineRun, out: Path) -> dict:
    """웹 화면용 증거 JSON을 만든다 (docs/data/evidence-v1.md)."""
    tables = run.path("pseudonymize")
    candidates = pd.read_parquet(run.path("score") / "candidates.parquet").head(run.config.top)
    with np.load(run.path("score") / "similarity.npz") as sims:
        similarity = {cid: sims[cid] for cid in candidates["cluster_id"]}
    return build_output(
        out,
        run_id=run.run_id,
        source=json.loads((tables / "source.json").read_text(encoding="utf-8")),
        candidates=candidates,
        similarity=similarity,
        comments=pd.read_parquet(run.path("preprocess") / "comments.parquet"),
        videos=pd.read_parquet(tables / "videos.parquet"),
        channels=pd.read_parquet(tables / "channels.parquet"),
        laws=json.loads(Path(run.config.laws).read_text(encoding="utf-8")),
        params=run.config.params,
    )
