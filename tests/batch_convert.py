#!/usr/bin/env python3
"""批量 Markdown -> PDF 转换脚本（普通脚本，pytest 不会收集本文件）。

两种任务来源：
  1. --dataset-dir DIR   扫描目录下所有 .md 文件
  2. --file-list FILE    从文本文件逐行读取 .md 路径（相对路径基于 --dataset-dir 解析）

输出目录 --export-dir 默认取 <dataset-dir>_PDF。默认跳过已存在且非空的 PDF
（断点续传），--no-resume 可关闭该行为。

示例：
  python tests/batch_convert.py --dataset-dir /data/ChinaTextbook
  python tests/batch_convert.py --file-list tests/logs/error-files-20260309.txt \
      --dataset-dir /data/ChinaTextbook --export-dir /data/ChinaTextbook_PDF --limit 20
"""
import argparse
import os
import sys
import time
import traceback
from pathlib import Path

from markpress.converter import convert_markdown_batch

DEFAULT_LOG_DIR = Path(__file__).resolve().parent / "logs"


def _env_path(name: str):
    value = os.environ.get(name)
    return Path(value) if value else None


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="批量将 Markdown 转换为 PDF（扫描数据集或重跑失败清单）"
    )
    parser.add_argument(
        "--dataset-dir",
        type=Path,
        default=_env_path("MARKPRESS_DATASET_DIR"),
        help="Markdown 数据集根目录；文件清单中的相对路径也基于此（可用 MARKPRESS_DATASET_DIR）",
    )
    parser.add_argument(
        "--export-dir",
        type=Path,
        default=_env_path("MARKPRESS_EXPORT_DIR"),
        help="PDF 输出根目录，默认 <dataset-dir>_PDF（可用 MARKPRESS_EXPORT_DIR）",
    )
    parser.add_argument(
        "--file-list",
        type=Path,
        help="待转换文件清单，每行一个路径，空行和 # 开头的行会被忽略",
    )
    parser.add_argument(
        "--theme", default="vue", help="主题名：academic / lark / github / vue（默认 vue）"
    )
    parser.add_argument("--batch-size", type=int, default=50, help="每批文件数（默认 50）")
    parser.add_argument("--limit", type=int, help="本次最多处理的文件数")
    parser.add_argument("--sleep", type=float, default=5.0, help="批次之间的休眠秒数（默认 5）")
    parser.add_argument(
        "--log-dir", type=Path, default=DEFAULT_LOG_DIR, help="日志输出目录（默认 tests/logs）"
    )
    parser.add_argument(
        "--no-resume", action="store_true", help="不跳过已存在且非空的 PDF"
    )
    return parser.parse_args()


def resolve_dirs(args: argparse.Namespace):
    dataset_dir = args.dataset_dir.resolve() if args.dataset_dir else None
    file_list = args.file_list.resolve() if args.file_list else None

    if file_list is not None:
        if not file_list.is_file():
            sys.exit(f"文件清单不存在: {file_list}")
    else:
        if dataset_dir is None:
            sys.exit("扫描模式需要 --dataset-dir（或设置 MARKPRESS_DATASET_DIR）")
        if not dataset_dir.is_dir():
            sys.exit(f"数据集目录不存在: {dataset_dir}")

    export_dir = args.export_dir
    if export_dir is None:
        if dataset_dir is None:
            sys.exit("文件清单模式需要 --export-dir")
        export_dir = dataset_dir.with_name(dataset_dir.name + "_PDF")
    return dataset_dir, export_dir.resolve(), file_list


def build_tasks(dataset_dir, export_dir, file_list, resume: bool):
    if file_list is not None:
        candidates = []
        for line in file_list.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            md_file = Path(line)
            if not md_file.is_absolute():
                md_file = (dataset_dir / md_file) if dataset_dir else Path.cwd() / md_file
            candidates.append(md_file)
    else:
        candidates = sorted(dataset_dir.rglob("*.md"))

    tasks = []
    for md_file in candidates:
        if not md_file.is_file():
            print(f"[跳过] 文件不存在: {md_file}")
            continue
        if dataset_dir is not None and md_file.is_relative_to(dataset_dir):
            relative = md_file.relative_to(dataset_dir)
        else:
            relative = Path(md_file.name)
        pdf_path = export_dir / relative.with_suffix(".pdf")
        if resume and pdf_path.exists() and pdf_path.stat().st_size > 0:
            continue
        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        tasks.append((str(md_file), str(pdf_path)))
    return len(candidates), tasks


def write_file(path: Path, content: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def main() -> int:
    args = parse_args()
    dataset_dir, export_dir, file_list = resolve_dirs(args)
    log_dir = args.log_dir.resolve()
    log_dir.mkdir(parents=True, exist_ok=True)

    source_desc = file_list.name if file_list else str(dataset_dir)
    run_stamp = time.strftime("%Y%m%d-%H%M%S")
    run_time = time.strftime("%Y-%m-%d %H:%M:%S")
    failed_files_output = log_dir / f"failed-files-{run_stamp}.txt"
    error_log_output = log_dir / f"error-{run_stamp}.log"
    report_output = log_dir / f"report-{run_stamp}.md"

    scanned, tasks = build_tasks(dataset_dir, export_dir, file_list, resume=not args.no_resume)
    if args.limit:
        tasks = tasks[: args.limit]

    print(f"任务来源: {source_desc}")
    print(f"扫描到 {scanned} 个 Markdown，待处理 {len(tasks)} 个（已跳过完成项）。")
    print(f"输出目录: {export_dir}")
    print(f"日志目录: {log_dir}")

    if not tasks:
        write_file(
            report_output,
            "\n".join([
                f"# Batch Test Report - {run_stamp}",
                f"生成时间: {run_time}",
                f"任务来源: {source_desc}",
                "待测文件数: 0",
                "说明: 没有可执行任务。",
            ]) + "\n",
        )
        print("所有文件均已转换完毕！")
        return 0

    write_file(
        error_log_output,
        "\n".join([
            f"[{run_time}] Batch 测试错误日志",
            f"任务来源: {source_desc}",
            f"待测文件总数: {len(tasks)}",
            "",
        ]) + "\n",
    )

    batch_size = max(1, args.batch_size)
    total_batches = (len(tasks) + batch_size - 1) // batch_size
    run_start = time.time()
    overall_failures = []
    batch_summaries = []
    fatal_batches = []

    for i in range(0, len(tasks), batch_size):
        batch = tasks[i : i + batch_size]
        current_batch_num = i // batch_size + 1

        print("\n" + "=" * 50)
        print(
            f"🚀 开始执行第 {current_batch_num}/{total_batches} 批次 "
            f"(文件 {i + 1} - {min(i + batch_size, len(tasks))})"
        )
        print("=" * 50)

        start_time = time.time()
        try:
            batch_result = convert_markdown_batch(
                batch,
                theme=args.theme,
                error_log_path=str(error_log_output),
            )
            overall_failures.extend(batch_result["failures"])
        except Exception as e:
            # 系统级防爆破：批次级崩溃也要记录并继续下一批
            print(f"\n[FATAL ERROR] 💀 第 {current_batch_num} 批次发生系统级崩溃！")
            fatal_time = time.strftime("%Y-%m-%d %H:%M:%S")
            fatal_batches.append({
                "batch": current_batch_num,
                "timestamp": fatal_time,
                "error_type": type(e).__name__,
                "error_message": str(e),
            })
            with open(error_log_output, "a", encoding="utf-8") as log_file:
                log_file.write(
                    f"[{fatal_time}] === 批次 {current_batch_num} 系统级致命崩溃 ===\n"
                )
                traceback.print_exc(file=log_file)
                log_file.write("\n\n" + "=" * 80 + "\n\n")

            print("已记录系统级错误，准备重置环境并执行下一批...")
            overall_failures.extend([
                {
                    "timestamp": fatal_time,
                    "input_path": input_path,
                    "output_path": output_path,
                    "error_type": type(e).__name__,
                    "error_message": f"批次级致命崩溃: {e}",
                }
                for input_path, output_path in batch
            ])
            batch_result = {
                "total": len(batch),
                "succeeded": 0,
                "failed": len(batch),
                "failures": [],
            }

        elapsed = time.time() - start_time
        batch_summaries.append({
            "batch": current_batch_num,
            "size": len(batch),
            "succeeded": batch_result["succeeded"],
            "failed": batch_result["failed"],
            "elapsed_seconds": elapsed,
        })
        print(f"\n✅ 批次 {current_batch_num} 结束。耗时: {elapsed:.2f} 秒")

        if args.sleep > 0:
            time.sleep(args.sleep)

    print("\n🎉 全部分批测试任务执行完毕。")

    failed_file_lines = [
        f"# Failed Files - {run_stamp}",
        f"生成时间: {run_time}",
        f"任务来源: {source_desc}",
        f"失败文件数: {len(overall_failures)}",
        "",
    ]
    failed_file_lines.extend(item["input_path"] for item in overall_failures)
    write_file(failed_files_output, "\n".join(failed_file_lines) + "\n")

    total_elapsed = time.time() - run_start
    total_success = sum(item["succeeded"] for item in batch_summaries)
    total_failed = sum(item["failed"] for item in batch_summaries)

    report_lines = [
        f"# Batch Test Report - {run_stamp}",
        f"生成时间: {run_time}",
        f"任务来源: {source_desc}",
        f"待测文件总数: {len(tasks)}",
        f"批次数: {total_batches}",
        f"成功数: {total_success}",
        f"失败数: {total_failed}",
        f"系统级崩溃批次: {len(fatal_batches)}",
        f"总耗时(秒): {total_elapsed:.2f}",
        "",
        "## 输出文件",
        f"- 错误详情日志: {error_log_output.name}",
        f"- 失败文件清单: {failed_files_output.name}",
        f"- 汇总报告: {report_output.name}",
        "",
        "## 批次统计",
    ]
    for item in batch_summaries:
        report_lines.append(
            f"- 第 {item['batch']}/{total_batches} 批: "
            f"总数 {item['size']}，成功 {item['succeeded']}，失败 {item['failed']}，"
            f"耗时 {item['elapsed_seconds']:.2f} 秒"
        )

    report_lines.extend(["", "## 失败文件"])
    if overall_failures:
        for failure in overall_failures:
            report_lines.append(
                f"- [{failure['timestamp']}] {failure['input_path']} | "
                f"{failure['error_type']}: {failure['error_message']}"
            )
    else:
        report_lines.append("- 无")

    report_lines.extend(["", "## 系统级崩溃批次"])
    if fatal_batches:
        for fatal in fatal_batches:
            report_lines.append(
                f"- [{fatal['timestamp']}] 第 {fatal['batch']} 批 | "
                f"{fatal['error_type']}: {fatal['error_message']}"
            )
    else:
        report_lines.append("- 无")

    write_file(report_output, "\n".join(report_lines) + "\n")

    print("\n📁 日志文件已生成:")
    print(f"- 错误详情日志: {error_log_output}")
    print(f"- 失败文件清单: {failed_files_output}")
    print(f"- 汇总报告: {report_output}")

    return 1 if overall_failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
