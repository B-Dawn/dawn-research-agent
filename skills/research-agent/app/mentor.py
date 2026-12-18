# -*- coding: utf-8 -*-
"""师生指导关系（mentorship）—— 学生须绑定教师后才能创建论文任务；教师可把论文共享给学生。

存储 data/mentorship.json：
  requests: [{"student","teacher","created","status":"pending"}]
  bindings: [{"student","teacher","created"}]

规则：
  - 学生（member）可向任意启用状态的教师发起指导申请；同一时间同一对只允许一条。
  - 教师同意后进入 bindings；一个学生同一时间只有一位指导教师（再次绑定需先解绑）。
  - 解绑/拒绝由教师操作；学生可撤销自己的待审申请。
"""
import json
import os
import time

import auth  # 复用 _DATA_DIR 体系与用户校验

_M_PATH = os.path.join(auth._DATA_DIR, "mentorship.json")


def _load():
    if not os.path.isfile(_M_PATH):
        return {"requests": [], "bindings": []}
    try:
        with open(_M_PATH, "r", encoding="utf-8") as f:
            obj = json.load(f)
    except Exception:
        return {"requests": [], "bindings": []}
    obj.setdefault("requests", [])
    obj.setdefault("bindings", [])
    return obj


def _save(obj):
    os.makedirs(os.path.dirname(_M_PATH), exist_ok=True)
    tmp = _M_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, _M_PATH)


def _user(name):
    return auth.find(name or "")


def _ok_user(u, role=None, active=True):
    if not u:
        return False
    if role and u.get("role") != role:
        return False
    if active and not u.get("active", True):
        return False
    return True


def _pending(obj, student, teacher):
    return any(r for r in obj["requests"]
               if r.get("status") == "pending"
               and r.get("student") == student and r.get("teacher") == teacher)


def teacher_of(student):
    """返回学生的指导教师用户名；未绑定返回 None。"""
    for b in _load().get("bindings", []):
        if b.get("student") == student:
            return b.get("teacher")
    return None


def students_of(teacher):
    """返回某教师的全部绑定学生名列表。"""
    return [b.get("student") for b in _load().get("bindings", [])
            if b.get("teacher") == teacher]


def status(name):
    """给前端的一次性状态：角色相关的绑定信息 + 待处理申请。"""
    u = _user(name)
    obj = _load()
    if not u:
        return {"ok": False, "error": "用户不存在"}
    role = u.get("role")
    out = {"ok": True, "role": role}
    if role == "member":
        t = teacher_of(name)
        out["teacher"] = t
        out["teacher_display"] = (_user(t) or {}).get("display", "") if t else ""
        out["my_requests"] = [r for r in obj["requests"]
                              if r.get("student") == name and r.get("status") == "pending"]
    elif role == "teacher":
        out["students"] = students_of(name)
        out["pending_requests"] = [r for r in obj["requests"]
                                   if r.get("teacher") == name and r.get("status") == "pending"]
    elif role == "admin":
        out["bindings"] = obj["bindings"]
        out["pending_requests"] = [r for r in obj["requests"]
                                   if r.get("status") == "pending"]
    return out


def request(student, teacher):
    su, tu = _user(student), _user(teacher)
    if not _ok_user(su, role="member"):
        return {"ok": False, "error": "只有学生账户需要申请指导教师"}
    if not _ok_user(tu, role="teacher"):
        return {"ok": False, "error": "目标不是可申请的教师账户（不存在、非教师或已停用）"}
    obj = _load()
    if teacher_of(student):
        return {"ok": False, "error": "你已绑定指导教师「%s」，如需更换请先请教师解绑"
                % (_user(teacher_of(student)) or {}).get("display", teacher_of(student))}
    if _pending(obj, student, teacher):
        return {"ok": False, "error": "已向该教师提交过申请，等待对方处理"}
    # 去重：该教师已有的 pending 申请里若含此学生（理论不会，双保险）
    obj["requests"].append({"student": student, "teacher": teacher,
                            "created": time.strftime("%Y-%m-%d %H:%M"),
                            "status": "pending"})
    _save(obj)
    return {"ok": True, "message": "指导申请已提交，等待「%s」确认"
            % (tu.get("display") or teacher)}


def approve(teacher, student):
    if not _ok_user(_user(teacher), role="teacher"):
        return {"ok": False, "error": "仅教师可处理指导申请"}
    obj = _load()
    hit = [r for r in obj["requests"]
           if r.get("status") == "pending"
           and r.get("student") == student and r.get("teacher") == teacher]
    if not hit:
        return {"ok": False, "error": "没有来自「%s」的待处理申请" % student}
    if teacher_of(student):
        # 学生已绑他人（并发）：清掉这条申请
        obj["requests"] = [r for r in obj["requests"] if r not in hit]
        _save(obj)
        return {"ok": False, "error": "该学生已绑定其他教师，本申请已作废"}
    for r in hit:
        r["status"] = "approved"
    obj["bindings"].append({"student": student, "teacher": teacher,
                            "created": time.strftime("%Y-%m-%d %H:%M")})
    _save(obj)
    return {"ok": True, "message": "已接受「%s」的指导申请" % (student)}


def reject(teacher, student):
    if not _ok_user(_user(teacher), role="teacher"):
        return {"ok": False, "error": "仅教师可处理指导申请"}
    obj = _load()
    before = len(obj["requests"])
    obj["requests"] = [r for r in obj["requests"]
                       if not (r.get("student") == student
                               and r.get("teacher") == teacher
                               and r.get("status") == "pending")]
    changed = len(obj["requests"]) != before
    if changed:
        _save(obj)
        return {"ok": True, "message": "已拒绝「%s」的指导申请" % student}
    return {"ok": False, "error": "没有来自「%s」的待处理申请" % student}


def unbind(teacher, student):
    if not _ok_user(_user(teacher), role="teacher"):
        return {"ok": False, "error": "仅教师可解除指导关系"}
    obj = _load()
    before = len(obj["bindings"])
    obj["bindings"] = [b for b in obj["bindings"]
                       if not (b.get("student") == student and b.get("teacher") == teacher)]
    if len(obj["bindings"]) != before:
        _save(obj)
        return {"ok": True, "message": "已解除与「%s」的指导关系" % student}
    return {"ok": False, "error": "与学生「%s」不存在指导关系" % student}


def cancel(student, teacher):
    obj = _load()
    before = len(obj["requests"])
    obj["requests"] = [r for r in obj["requests"]
                       if not (r.get("student") == student
                               and r.get("teacher") == teacher
                               and r.get("status") == "pending")]
    if len(obj["requests"]) != before:
        _save(obj)
        return {"ok": True, "message": "已撤回对「%s」的申请" % teacher}
    return {"ok": False, "error": "没有可撤回的申请"}
