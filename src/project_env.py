"""总体项目环境：克隆/拉取前端与后端主程序，读取最近更新时间。"""
import git_util


def project_dir(base, cfg, which):
    return cfg.fe_dir(base) if which == "fe" else cfg.be_dir(base)


def ensure_project(base, cfg, which):
    proj = project_dir(base, cfg, which)
    if proj.exists() and (proj / ".git").exists():
        return proj
    pc = cfg.fe if which == "fe" else cfg.be
    label = "前端" if which == "fe" else "后端"
    if not pc["gitUrl"]:
        raise RuntimeError(f"未配置{label}项目 git 地址（请在设置中填写）")
    git_util.clone(pc["gitUrl"], proj, pc["branch"])
    return proj


def pull_project(base, cfg, which):
    proj = project_dir(base, cfg, which)
    pc = cfg.fe if which == "fe" else cfg.be
    return git_util.pull(proj, branch=pc["branch"])


def last_update(base, cfg, which):
    proj = project_dir(base, cfg, which)
    if not (proj / ".git").exists():
        return "未克隆"
    try:
        out = git_util.log(proj, 1)
        return out[0] if out else "无提交"
    except Exception:
        return "未知"
