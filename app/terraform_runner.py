import os
import shutil
import subprocess


def run_terraform_plan(file_path, request_id):
    work_dir = f"terraform_runs/{request_id}"
    os.makedirs(work_dir, exist_ok=True)

    target_file = os.path.join(work_dir, "main.tf")
    shutil.copy(file_path, target_file)

    init_result = subprocess.run(
        ["terraform", "init"],
        cwd=work_dir,
        capture_output=True,
        text=True
    )

    if init_result.returncode != 0:
        return {
            "success": False,
            "step": "init",
            "output": init_result.stderr
        }

    plan_result = subprocess.run(
        ["terraform", "plan"],
        cwd=work_dir,
        capture_output=True,
        text=True
    )

    return {
        "success": plan_result.returncode == 0,
        "step": "plan",
        "output": plan_result.stdout if plan_result.returncode == 0 else plan_result.stderr
    }


def run_terraform_apply(request_id):
    work_dir = f"terraform_runs/{request_id}"

    apply_result = subprocess.run(
        ["terraform", "apply", "-auto-approve"],
        cwd=work_dir,
        capture_output=True,
        text=True
    )

    return {
        "success": apply_result.returncode == 0,
        "step": "apply",
        "output": apply_result.stdout if apply_result.returncode == 0 else apply_result.stderr
    }