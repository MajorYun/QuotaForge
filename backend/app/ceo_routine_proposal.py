"""Immutable, signed CEO requests; owner approves exactly the displayed scope.

Identity alone grants no inventory access. An explicit all_current selector is
resolved to a fixed snapshot at request time and shown in the owner desktop.
Scope/policy drift requires a fresh signed request, never automatic expansion.
"""
from __future__ import annotations

import math

from .services.delegation import GrantError
from .services import budget, ceo_scope

LABELS = {
    "project.list":"查看项目列表", "project.get":"查看项目", "project.bind":"绑定或解绑团队",
    "project.initialize":"从已批准来源初始化项目与分支",
    "team.list":"查看团队", "team.create":"创建团队", "team.update":"修改团队", "team.archive":"归档团队（保留历史）",
    "role.list":"查看角色", "role.create":"创建内置角色", "role.update":"调整角色、提示词与模型",
    "model.list":"查看已批准账号组中的模型",
    "task.card":"创建精确任务卡", "task.list":"查看任务列表", "task.status":"查看任务状态",
    "task.schedule":"查看任务编排", "task.execute":"执行受控订阅开发与双审",
    "task.reaudit":"仅重新审查已验证且未改变的交付物",
    "task.reassign":"改派未开始任务", "task.adjust":"调整未开始任务优先级",
    "task.pause":"暂停排队任务", "task.resume":"恢复未开始任务", "task.stop":"停止任务",
    "task.events":"查看脱敏事件", "task.usage":"查看实际用量", "task.evidence":"查看测试与审查证据",
    "task.result":"查看可信文件成果", "task.diff":"查看可信差异",
    "budget.list":"查看预算", "budget.lower":"收紧项目或任务预算", "capabilities":"查看能力目录",
    "task.maintenance_card":"独立授权的候选工作树维护任务",
}
_EXECUTE = {"task.execute","task.reaudit","maintenance.execute"}


def require(ok, message):
    if not ok:
        raise GrantError(message)


def operation_views(operations):
    return [{"id":op,"label":LABELS.get(op,op)} for op in sorted(operations)]


def select_ids(value, eligible, name, *, all_current=False):
    if all_current and value == "all_current":
        value = [item["id"] for item in eligible]
    require(type(value) is list and len(value)<=64
            and all(type(i) is int and i>0 for i in value)
            and len(value)==len(set(value)),f"{name}应为明确且不重复的编号清单")
    available={item["id"]:item for item in eligible}
    require(set(value)<=set(available),f"{name}已不可用或不属于可批准范围")
    return [available[i] for i in sorted(value)]


async def budget_prepare(db, raw, projects):
    require(type(raw) is list and len(raw)<=32,"预算申请格式不合法")
    latest=await budget._latest_policies(db) if raw else []
    result=[]; seen=set()
    for item in raw:
        require(type(item) is dict and set(item)=={"project","unit","window","cap"},"预算必须明确项目、单位、窗口、上限")
        project,unit,window,cap=(item[k] for k in ("project","unit","window","cap"))
        require(type(project) is int and project in projects and unit in ("tokens","credits","usd")
                and window in ("total","day","month") and type(cap) in (int,float)
                and math.isfinite(cap) and 0<=cap<=1e9,"预算项目或上限不合法")
        key=(project,unit,window)
        require(key not in seen,"预算策略重复")
        seen.add(key)
        currency="USD" if unit=="usd" else None
        old=next((p for p in latest if (p.scope,p.scope_id,p.unit,p.currency,p.window)==
                  ("project",str(project),unit,currency,window)),None)
        require(not old or (not old.frozen and (old.cap is None or cap<=old.cap)),
                "申请只能新设有限预算或收紧已有项目预算，不能提升或解除")
        result.append(dict(project=project,unit=unit,window=window,cap=cap,
                           revision=old.revision if old else 0,previousCap=old.cap if old else None,
                           currency=currency))
    return sorted(result,key=lambda x:(x["project"],x["unit"],x["window"]))


def budget_views(budgets, projects):
    names={p["id"]:p["name"] or f"项目 #{p['id']}" for p in projects}
    return [{**{k:b[k] for k in ("project","unit","window","cap","previousCap","revision")},
             "label":(names.get(b["project"]) or "项目 #%s" % b["project"]) + " · 持续生效的项目预算（不是仅本授权）"}
            for b in budgets]


async def apply_budgets(db, budgets):
    for b in budgets:
        if b["revision"] and b["cap"]==b["previousCap"]:
            continue
        await budget.set_policy(db,scope="project",scope_id=b["project"],unit=b["unit"],
                                currency=b["currency"],window=b["window"],cap=b["cap"])


async def prepare(db, spec):
    from . import ceo_routine_ops as ops
    keys={"projects","accounts","tests","minutes","taskLimit","operations","budget"}
    require(type(spec) is dict and keys<=set(spec)<=keys|{"initializations","maintenance"},
            "签名申请须明确项目、账号、测试、期限、任务次数、操作范围与预算")
    minutes,count=spec["minutes"],spec["taskLimit"]
    require(type(minutes) is int and 0<=minutes<=31*1440
            and type(count) is int and 0<=count<=100,"授权期限或次数不合法")
    requested=spec["operations"]
    require(type(requested) is list and 0<len(requested)<=80
            and all(type(op) is str and op in ops.OPS for op in requested)
            and len(set(requested))==len(requested),"申请包含未知或重复的操作")
    require(count>0 or not (_EXECUTE & set(requested)),"执行权限需要明确的任务次数上限")
    inv=await ops.inventory(db,include_tests=True)
    projects=select_ids(spec["projects"],inv["projects"],"项目",all_current=True)
    accounts=select_ids(spec["accounts"],inv["accounts"],"账户组",all_current=True)
    ids=[p["id"] for p in projects]
    tests=select_ids(spec["tests"],[p for p in projects if p.get("test_digest")],"固定项目测试")
    selected=await ops.scopes(db,ids,[a["id"] for a in accounts])
    test_pins={str(p["id"]):p["test_digest"] for p in tests}
    budgets=await budget_prepare(db,spec["budget"],set(ids))
    initializations={}
    init_view=[]
    if "initializations" in spec:
        require(type(spec["initializations"]) is list and len(spec["initializations"])<=4,
                "初始化申请格式不合法")
        if spec["initializations"]:
            require("project.initialize" in requested,"初始化须明确申请 project.initialize 操作")
            from . import ceo_project_init
            initializations=await ceo_project_init.prepare(db,spec["initializations"],selected)
            init_view=ceo_project_init.proposal_view(initializations)
    maintenance={}
    maintenance_view=[]
    if "maintenance" in spec:
        require(type(spec["maintenance"]) is list and len(spec["maintenance"])<=4,"维护申请格式不合法")
        if spec["maintenance"]:
            require("task.maintenance_card" in requested,"维护须明确申请 task.maintenance_card 操作")
            from . import ceo_project_init
            maintenance=await ceo_project_init.prepare_maintenance(db,spec["maintenance"],selected)
            maintenance_view=ceo_project_init.maintenance_view(maintenance)
    state=dict(proposal_version=2,ops=sorted(requested),tests=test_pins,budget=budgets,
               initializations=initializations,maintenance=maintenance,maintenanceUsed={},**selected)
    view=dict(projects=[dict(id=p["id"],name=p["name"] or f"项目 #{p['id']}",path=p["path"]) for p in projects],
              accounts=[dict(id=a["id"],label=a["label"] or f"账号 #{a['id']}",provider=a.get("provider",a.get("kind","")),
                             execution=a["execution"]) for a in accounts],
              tests=[dict(id=p["id"],name=p["name"] or f"项目 #{p['id']}",path=ceo_scope.TEST) for p in tests],
              minutes=minutes,taskLimit=count,operations=operation_views(requested),
              budget=budget_views(budgets,projects),initializations=init_view,maintenance=maintenance_view)
    return state,view
