"""Run Moondream QA over a backend-rendered trusted NAIP preview."""

from __future__ import annotations

import argparse
import importlib
import json
import os
from pathlib import Path
import sys
import time


PROMPTS = {
    "qa_water_presence": "Does this NAIP aerial image crop visibly contain water? Answer with a concise verdict and one supporting observation.",
    "describe_current_naip_water_view": "Describe this NAIP aerial image crop for water-recognition QA in two concise sentences.",
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--preview", required=True)
    parser.add_argument("--prompt-id", required=True, choices=sorted(PROMPTS))
    parser.add_argument("--model", required=True)
    parser.add_argument("--api-key", default="")
    parser.add_argument("--local", action="store_true")
    return parser.parse_args()


def emit_progress(stage: str, status: str, detail: str, **metrics: object) -> None:
    payload = {"stage": stage, "status": status, "detail": detail}
    if metrics:
        payload["metrics"] = metrics
    print("TARGET_RECOGNITION_PROGRESS " + json.dumps(payload, ensure_ascii=False), flush=True)


def query_with_retry(model, image, prompt, retries: int = 3):
    """Moondream 云端调用带重试。

    api.moondream.ai 走海外 Cloudflare,国内访问偶发 SSL UNEXPECTED_EOF / 网络中断,
    重试几次能吸收大部分间歇性失败。
    """
    last_err: Exception | None = None
    for attempt in range(retries):
        try:
            return model.query(image, prompt)["answer"]
        except Exception as err:  # 云端网络/SSL 错误种类多,统一捕获重试
            last_err = err
            if attempt < retries - 1:
                time.sleep(1.5 * (attempt + 1))
    assert last_err is not None
    raise last_err


def main() -> int:
    args = parse_args()
    preview_path = Path(args.preview)
    if not preview_path.exists():
        raise FileNotFoundError(f"Preview image not found: {preview_path}")

    pil_image = importlib.import_module("PIL.Image")
    moondream = importlib.import_module("moondream")
    # api_key is optional: kestrel downloads base model weights from the public
    # HuggingFace Hub (no key). Only fine-tune adapters need moondream API auth.
    api_key = args.api_key or os.getenv("MOONDREAM_API_KEY") or os.getenv("AI_WEBGIS_MOONDREAM_API_KEY")

    emit_progress("inference", "pending", "Running Moondream NAIP QA")
    image = pil_image.open(preview_path)
    # max_batch_size 仅本地模式(PhotonVL)接受；云端 CloudVL 不认该参数,无条件传会让云端调用报错。
    vl_kwargs = {"api_key": api_key, "local": args.local, "model": args.model}
    if args.local:
        vl_kwargs["max_batch_size"] = 1
    model = moondream.vl(**vl_kwargs)
    answer = query_with_retry(model, image, PROMPTS[args.prompt_id])
    result = {
        "summary": str(answer),
        "metrics": [
            {"label": "model", "value": args.model},
            {"label": "prompt", "value": args.prompt_id},
            {"label": "preview", "value": preview_path.name},
        ],
    }
    emit_progress("complete", "success", "Moondream NAIP QA complete", prompt=args.prompt_id)
    print("TARGET_RECOGNITION_RESULT " + json.dumps(result, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        emit_progress("failed", "error", str(exc))
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
