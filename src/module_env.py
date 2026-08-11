"""模块环境：每个模块是 modules/<fe-|be-><name>/ 下的独立 git 仓库，可同步/提交/生成代码。"""
import os
import shutil
import hashlib
from pathlib import Path

import git_util


def list_modules(cfg):
    return [m["name"] for m in cfg.modules]


def scan_dir_modules(base, cfg):
    """自动读取前端/后端模块目录里实际存在的模块（不依赖 client.json 配置）。

    前端候选目录：syncTargetFe（配置的总项目内落点）、<前端实际目录>/src/modules、modulesDirFe（客户端源）
    后端候选目录：syncTargetBe（配置的总项目内落点）、<后端实际目录>/epf-admin/modules、modulesDirBe（客户端源）
    （<前端/后端实际目录> 取 client.json 里配置的 fe.dir / be.dir，未配则默认 project/ 下。）
    返回 [{"name", "type": "fe"/"be", "path": "实际目录", "where": "总项目"/"客户端源"}]
    - 目录存在才扫描；跳过隐藏目录（. / _ 开头）；
    - 同一 (type, name) 只记一次（候选目录按顺序优先）；
    - 结果按 type 分组、name 排序。
    """
    out = []
    seen = set()
    groups = (
        ("fe", (
            cfg._abs(base, cfg.syncTargetFe),
            Path(cfg.fe_dir(base)) / "src" / "modules",
            cfg._abs(base, cfg.modulesDirFe),
        )),
        ("be", (
            cfg._abs(base, cfg.syncTargetBe),
            Path(cfg.be_dir(base)) / "epf-admin" / "modules",
            cfg._abs(base, cfg.modulesDirBe),
        )),
    )
    for mtype, dirs in groups:
        seen_dirs = set()
        for t in dirs:
            d = Path(t)
            if not d.is_dir() or str(d) in seen_dirs:
                continue
            seen_dirs.add(str(d))
            where = "客户端源" if d == Path(cfg._abs(base, cfg.modulesDirFe if mtype == "fe" else cfg.modulesDirBe)) else "总项目"
            for child in sorted(d.iterdir()):
                if not child.is_dir() or child.name.startswith((".", "_")):
                    continue
                key = (mtype, child.name)
                if key in seen:
                    continue
                seen.add(key)
                out.append({
                    "name": child.name,
                    "type": mtype,
                    "path": str(child),
                    "where": where,
                })
    return out


def add_module(base, cfg, name, mtype, git_url, branch="main"):
    if cfg.module_record(name):
        raise RuntimeError(f"模块已存在: {name}")
    d = cfg.module_dir(base, name)
    if d.exists():
        raise RuntimeError(f"模块目录已存在: {name}")
    git_util.clone(git_url, d, branch)
    cfg.modules.append({"name": name, "type": mtype, "gitUrl": git_url, "branch": branch})


def remove_module(cfg, name):
    cfg.modules = [m for m in cfg.modules if m["name"] != name]


def module_dir(base, cfg, name):
    return cfg.module_dir_resolve(base, name)


def module_status(base, cfg, name):
    d = cfg.module_dir_resolve(base, name)
    if not d.exists():
        return "missing"
    if not (d / ".git").exists():
        return "local"
    return "dirty" if git_util.dirty(d) else "clean"


def sync_module(base, cfg, name):
    src = cfg.module_dir_resolve(base, name)
    tgt = cfg.sync_target(base, name)
    if not src.exists():
        raise RuntimeError(f"模块不存在: {name}")
    if tgt.exists():
        shutil.rmtree(tgt)
    shutil.copytree(src, tgt, ignore=shutil.ignore_patterns(".git"))
    return tgt


def sync_all(base, cfg):
    synced = []
    for m in cfg.modules:
        sync_module(base, cfg, m["name"])
        synced.append(m["name"])
    return synced


def _snap_dir(d):
    """目录快照：相对路径 -> 内容 MD5。忽略 .git，用于双向同步的改动检测。

    用内容哈希而非 (size, mtime)，可可靠检测任意内容变化（避免某些文件系统
    mtime 分辨率粗、同长度改写漏判的问题）。
    """
    snap = {}
    d = Path(d)
    if not d.exists():
        return snap
    for root, dirs, files in os.walk(d):
        if ".git" in dirs:
            dirs.remove(".git")
        for f in files:
            p = Path(root) / f
            try:
                h = hashlib.md5()
                with open(p, "rb") as fh:
                    for chunk in iter(lambda: fh.read(65536), b""):
                        h.update(chunk)
                rel = str(p.relative_to(d)).replace("\\", "/")
                snap[rel] = h.hexdigest()
            except OSError:
                pass
    return snap


def _copy_file(s, d):
    d.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(s, d)


def sync_module_bidir(base, cfg, name, snap_src, snap_tgt, on_log=None):
    """双向同步模块源目录与同步目标目录（基于上次快照检测单侧改动后复制）。

    返回同步后的最新快照 (new_src, new_tgt)。两侧都改动的文件以「总项目」为准。
    删除不传播（安全起见，避免自动误删）。
    """
    mtype = cfg.module_type(name) or "fe"
    src = cfg.module_dir_resolve(base, name)
    tgt = cfg.sync_target(base, name)

    def _log(msg):
        if on_log:
            on_log(mtype, msg)

    if not src.exists():
        return snap_src, snap_tgt
    # 目标不存在：单向建立
    if not tgt.exists():
        tgt.parent.mkdir(parents=True, exist_ok=True)
        if tgt.exists():
            shutil.rmtree(tgt)
        shutil.copytree(src, tgt, ignore=shutil.ignore_patterns(".git"))
        _log(f"⟳ 初始化同步 {name} -> 总项目")
        return _snap_dir(src), _snap_dir(tgt)

    cur_src = _snap_dir(src)
    cur_tgt = _snap_dir(tgt)
    src_changed = {r for r, v in cur_src.items() if snap_src.get(r) != v}
    tgt_changed = {r for r, v in cur_tgt.items() if snap_tgt.get(r) != v}
    conflict = src_changed & tgt_changed

    for r in src_changed - conflict:
        _copy_file(src / r, tgt / r)
    for r in tgt_changed - conflict:
        _copy_file(tgt / r, src / r)
    for r in conflict:
        _copy_file(tgt / r, src / r)
        _log(f"⚠ {name}: 两侧都改了 {r}，以总项目为准")

    if src_changed or tgt_changed:
        _log(f"⟳ 双向同步 {name}（src {len(src_changed)} / tgt {len(tgt_changed)} 项变动）")
    return _snap_dir(src), _snap_dir(tgt)


def sync_module_pull(base, cfg, name, snap_src, snap_tgt, on_log=None):
    """单向同步：总项目同步目录(tgt=主程序里的模块目录) -> 导入的模块目录(src=模块源)。

    仅把「总项目侧」相对上次快照发生改动、且与模块当前内容不同的文件，覆盖回模块源。
    模块源自身的改动不会被推回总项目（由手动「同步到总体」负责）。删除不传播（安全）。
    若主程序里还没有该模块目录（tgt 缺失），先自动从模块源建立一份（忽略 .git），
    保证「主程序改动 -> 模块源」链路可用。
    返回 (new_src, new_tgt) 供调用方更新快照。
    """
    mtype = cfg.module_type(name) or "fe"
    src = cfg.module_dir_resolve(base, name)
    tgt = cfg.sync_target(base, name)

    def _log(msg):
        if on_log:
            on_log(mtype, msg)

    if not src.exists():
        return snap_src, snap_tgt
    if not tgt.exists():
        # 主程序里还没有模块目录：先从模块源建立一份，之后主程序里的改动即可同步回模块源。
        tgt.parent.mkdir(parents=True, exist_ok=True)
        if tgt.exists():
            shutil.rmtree(tgt)
        shutil.copytree(src, tgt, ignore=shutil.ignore_patterns(".git"))
        _log(f"⟳ 已建立主程序模块目录 {name}（自动从模块源初始化）")
        return _snap_dir(src), _snap_dir(tgt)
    cur_src = _snap_dir(src)
    cur_tgt = _snap_dir(tgt)
    tgt_changed = {r for r, v in cur_tgt.items() if snap_tgt.get(r) != v}
    copied = 0
    for r in tgt_changed:
        if cur_src.get(r) != cur_tgt.get(r):
            _copy_file(tgt / r, src / r)
            copied += 1
    if copied:
        _log(f"⟳ 自动同步（主程序→模块源）{name}，{copied} 项变动")
    return _snap_dir(src), _snap_dir(tgt)


def commit_push(base, cfg, name, message, remote="origin"):
    git_util.add_commit_push(cfg.module_dir_resolve(base, name), message, remote)


def module_commits(base, cfg, name, n=10):
    d = cfg.module_dir_resolve(base, name)
    if not (d / ".git").exists():
        return ["本地模块（无 Git），无提交记录"]
    return git_util.log(d, n)


# ---------- 代码生成（模板）----------
FE_PAGE = '''<template>
  <div class="__FEAT__">
    <epf-table :data="list" :columns="columns" />
  </div>
</template>

<script setup lang="ts">
import { ref } from "vue"
const feat = "__FEAT__"
const list = ref([])
const columns = []
</script>
'''
FE_API = '''import { createApi } from "@/plugins/api-factory"
export const __NAME__Api = createApi("/api/epf-admin/admin/__NAME__")
'''
FE_ROUTER = '''import { RouteRecordRaw } from "vue-router"
export const __CAP__Routes: RouteRecordRaw[] = []
'''
BE_ENTITY = '''package com.epf.modules.__NAME__;

import com.baomidou.mybatisplus.annotation.TableName;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.IdType;
import java.time.LocalDateTime;

@TableName("__NAME_____FEAT__")
public class __CAP__ {
    @TableId(type = IdType.ASSIGN_UUID)
    private String id;
    private String name;
    private LocalDateTime createTime;
    // TODO: 根据字段补充属性
}
'''
BE_MAPPER = '''package com.epf.modules.__NAME__;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;

public interface __CAP__Mapper extends BaseMapper<__CAP__> {
}
'''
BE_SERVICE = '''package com.epf.modules.__NAME__;

import com.baomidou.mybatisplus.extension.service.impl.ServiceImpl;
import org.springframework.stereotype.Service;

@Service
public class __CAP__Service extends ServiceImpl<__CAP__Mapper, __CAP__> {
}
'''
BE_CONTROLLER = '''package com.epf.modules.__NAME__;

import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.bind.annotation.RequestMapping;

@RestController
@RequestMapping("/admin/__NAME__/__FEAT__")
public class __CAP__Controller {
    // TODO: 注入 __CAP__Service 并实现接口
}
'''
BE_PERM = "-- 权限码：INSERT INTO sys_relpermission(obj_type,permission_code) VALUES('role','__NAME__:__FEAT__:select');\n"


def gen_feature(base, cfg, name, feat_name, fields_text=""):
    mdir = cfg.module_dir_resolve(base, name)
    mtype = cfg.module_type(name)
    cap = feat_name[0].upper() + feat_name[1:]
    created = []
    if mtype == "fe":
        p = mdir / "pages" / f"{cap}.vue"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(
            FE_PAGE.replace("__FEAT__", feat_name)
            .replace("__CAP__", cap)
            .replace("__NAME__", name),
            encoding="utf-8",
        )
        created.append(str(p))
        a = mdir / "api.ts"
        if not a.exists():
            a.write_text(FE_API.replace("__NAME__", name), encoding="utf-8")
            created.append(str(a))
        r = mdir / "router.ts"
        if not r.exists():
            r.write_text(
                FE_ROUTER.replace("__CAP__", cap).replace("__NAME__", name),
                encoding="utf-8",
            )
            created.append(str(r))
    else:
        ent = mdir / "entity" / f"{cap}.java"
        ent.parent.mkdir(parents=True, exist_ok=True)
        ent.write_text(
            BE_ENTITY.replace("__CAP__", cap)
            .replace("__NAME__", name)
            .replace("__FEAT__", feat_name),
            encoding="utf-8",
        )
        created.append(str(ent))
        mp = mdir / "mapper" / f"{cap}Mapper.java"
        mp.parent.mkdir(parents=True, exist_ok=True)
        mp.write_text(
            BE_MAPPER.replace("__CAP__", cap).replace("__NAME__", name),
            encoding="utf-8",
        )
        created.append(str(mp))
        sv = mdir / "service" / f"{cap}Service.java"
        sv.parent.mkdir(parents=True, exist_ok=True)
        sv.write_text(
            BE_SERVICE.replace("__CAP__", cap).replace("__NAME__", name),
            encoding="utf-8",
        )
        created.append(str(sv))
        ct = mdir / "controller" / f"{cap}Controller.java"
        ct.parent.mkdir(parents=True, exist_ok=True)
        ct.write_text(
            BE_CONTROLLER.replace("__CAP__", cap)
            .replace("__NAME__", name)
            .replace("__FEAT__", feat_name),
            encoding="utf-8",
        )
        created.append(str(ct))
        sql = mdir / "permission.sql"
        with open(sql, "a", encoding="utf-8") as f:
            f.write(BE_PERM.replace("__NAME__", name).replace("__FEAT__", feat_name))
        created.append(str(sql))
    return created
