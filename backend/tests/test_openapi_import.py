"""导入接口文档（docs/15 RS-07）：解析、预览、导入、按参数位置发请求。

上游用 httpx.MockTransport 打桩，不发网络请求。
"""
import asyncio
import json
import uuid
from dataclasses import asdict

import httpx
import pytest

from app.db.models import AuditLog, Tool, ToolCall
from app.db.session import SessionLocal
from app.tools import executor, openapi_import
from app.tools.openapi_doc import MAX_CONTENT_BYTES, OpenApiError
from app.tools.permission import ToolCallContext

PREFIX = "pytest_oa_" + uuid.uuid4().hex[:6]
BASE = "https://api.pets.test/v1"

PETS = """
openapi: 3.0.3
info: {title: 宠物商店, version: 1.0.0}
servers:
  - url: https://{region}.pets.test/v1
    variables: {region: {default: api}}
security: [{token: []}]
paths:
  /pets/{petId}:
    parameters:
      - {name: petId, in: path, required: true, description: 宠物编号, schema: {type: integer}}
      - {name: X-Trace-Id, in: header, schema: {type: string}}
    get:
      operationId: getPet
      summary: 查一只宠物
      parameters:
        - {name: fields, in: query, schema: {type: array, items: {type: string}}}
        - {name: X-API-Key, in: header, schema: {type: string}}
    put:
      operationId: updatePet
      summary: 改一只宠物
      requestBody:
        content:
          application/json:
            schema: {$ref: '#/components/schemas/Pet'}
    delete: {operationId: deletePet, summary: 删一只宠物}
  /pets/batch:
    post:
      summary: 批量新增
      requestBody:
        required: true
        content:
          application/json:
            schema: {type: array, items: {$ref: '#/components/schemas/Pet'}}
  /pets/photo:
    post:
      operationId: uploadPhoto
      requestBody: {content: {multipart/form-data: {schema: {type: object}}}}
components:
  securitySchemes: {token: {type: http, scheme: bearer}}
  schemas:
    Pet:
      type: object
      required: [name, id]
      properties:
        id: {type: integer, readOnly: true}
        name: {type: string, description: 名字}
        petId: {type: string, description: 外部编号}
        status: {type: string, enum: [在售, 已售], default: 在售}
        tags: {type: array, items: {type: string}}
        owner: {allOf: [{$ref: '#/components/schemas/Owner'}], description: 主人}
    Owner:
      type: object
      required: [phone]
      properties: {phone: {type: string}, age: {anyOf: [{type: integer}, {type: 'null'}]}}
"""


def _doc(paths: dict, **extra) -> str:
    return json.dumps({"openapi": "3.0.0", "info": {"title": "t"}, "servers": [{"url": BASE}], "paths": paths, **extra}, ensure_ascii=False)


def _op(content: str, key: str) -> openapi_import.Operation:
    return next(op for op in openapi_import.parse(content).operations if op.key == key)


def _body(schema: dict, **extra) -> dict:
    return {"requestBody": {"content": {"application/json": {"schema": schema}}, **extra}}


# ---------- 解析 ----------

def test_document_header_is_read():
    doc = openapi_import.parse(PETS)
    assert (doc.title, doc.version, doc.base_url, doc.auth, doc.notes) == ("宠物商店", "1.0.0", BASE, {"type": "bearer"}, [])
    assert [op.key for op in doc.operations] == [
        "GET /pets/{petId}", "PUT /pets/{petId}", "DELETE /pets/{petId}", "POST /pets/batch", "POST /pets/photo"]


def test_parameters_keep_their_location_and_original_name():
    op = _op(PETS, "GET /pets/{petId}")
    props = op.parameters["properties"]
    assert op.name == "getPet" and op.description == "查一只宠物"
    assert props["petId"] == {"type": "integer", "description": "宠物编号", "location": "path"}
    assert props["X_Trace_Id"]["location"] == "header" and props["X_Trace_Id"]["remote_name"] == "X-Trace-Id"
    assert op.parameters["required"] == ["petId"]
    # 查询数组默认展开成重复参数，要还原成真数组才发得对
    assert op.degraded_params == ["fields"]
    # 像凭据的请求头不能让模型填，提示去鉴权里配
    assert "X_API_Key" not in props and any("X-API-Key" in n and "鉴权" in n for n in op.notes)


def test_body_fields_become_parameters():
    op = _op(PETS, "PUT /pets/{petId}")
    props = op.parameters["properties"]
    assert "id" not in props, "只读字段不该让模型传"
    # 路径与请求体都有 petId：请求体那个改名，发送时换回原名
    assert props["petId"]["location"] == "path"
    assert props["body_petId"]["remote_name"] == "petId" and props["body_petId"]["location"] == "body"
    assert props["status"]["enum"] == ["在售", "已售"] and "默认 在售" in props["status"]["description"]
    assert op.parameters["required"] == ["petId", "name"]
    assert op.degraded_params == ["tags", "owner"]
    assert props["tags"]["description"] == "请传 JSON 数组，元素是文本"
    assert props["owner"]["description"] == "主人（请传 JSON 对象，字段：phone（文本，必填）、age（整数））"


def test_array_body_becomes_one_whole_body_parameter():
    op = _op(PETS, "POST /pets/batch")
    assert op.name == "post_pets_batch"  # 没有 operationId
    assert list(op.parameters["properties"]) == ["body"] and op.parameters["required"] == ["body"]
    assert op.parameters["properties"]["body"]["location"] == "whole_body" and op.degraded_params == ["body"]


def test_unsupported_body_is_listed_with_reason():
    op = _op(PETS, "POST /pets/photo")
    assert op.error == "请求体是 multipart/form-data，目前只支持 JSON"


def test_swagger2_document():
    doc = openapi_import.parse(json.dumps({
        "swagger": "2.0", "info": {"title": "旧系统"}, "host": "old.test", "basePath": "/api", "schemes": ["http"],
        "securityDefinitions": {"k": {"type": "apiKey", "in": "header", "name": "X-Key"}},
        "definitions": {"Order": {"type": "object", "required": ["sku"], "properties": {"sku": {"type": "string"}, "n": {"type": "integer"}}}},
        "paths": {
            "/orders": {"post": {"operationId": "下单", "parameters": [
                {"name": "body", "in": "body", "required": True, "schema": {"$ref": "#/definitions/Order"}},
                {"name": "ids", "in": "query", "type": "array", "items": {"type": "integer"}},
            ]}},
            "/upload": {"post": {"parameters": [{"name": "f", "in": "formData", "type": "file"}]}},
        },
    }))
    assert doc.base_url == "http://old.test/api" and doc.auth == {"type": "api_key", "location": "header", "name": "X-Key"}
    order, upload = doc.operations
    assert order.name == "post_orders"  # 中文 operationId 做不了函数名
    assert set(order.parameters["properties"]) == {"ids", "sku", "n"} and order.parameters["required"] == ["sku"]
    # Swagger 2.0 的数组默认逗号连接：就是普通文本，不还原成数组
    assert order.degraded_params == [] and "逗号" in order.parameters["properties"]["ids"]["description"]
    assert "表单" in upload.error


@pytest.mark.parametrize("schema, expected", [
    ({"type": ["string", "null"]}, "string"),
    ({"anyOf": [{"type": "integer"}, {"type": "null"}]}, "integer"),
    ({"oneOf": [{"type": "integer"}, {"type": "string"}]}, "string"),
    ({"enum": ["a", "b"]}, "string"),
    ({"allOf": [{"type": "boolean"}]}, "boolean"),
], ids=["3.1可空", "FastAPI可选", "标量多选一", "只写枚举", "单个allOf"])
def test_scalar_schemas_are_recognised(schema, expected):
    op = _op(_doc({"/x": {"get": {"parameters": [{"name": "v", "in": "query", "schema": schema}]}}}), "GET /x")
    assert op.parameters["properties"]["v"]["type"] == expected and op.degraded_params == []


@pytest.mark.parametrize("name", ["config", "run_manager", "self", "model_config", "_x", "1st", "a.b", "过滤"])
def test_names_the_model_cannot_use_are_renamed(name):
    """config、run_manager 会被 LangChain 当成自己的参数悄悄吃掉，必须换名，发送时再换回来。"""
    op = _op(_doc({"/x": {"get": {"parameters": [{"name": name, "in": "query", "schema": {"type": "string"}}]}}}), "GET /x")
    [(declared, prop)] = op.parameters["properties"].items()
    assert op.error is None and declared != name and prop["remote_name"] == name


def test_big_body_collapses_and_too_many_optionals_are_dropped_with_note():
    fields = {f"f{i}": {"type": "string"} for i in range(25)}
    op = _op(_doc({"/x": {"post": _body({"type": "object", "properties": fields})}}), "POST /x")
    assert list(op.parameters["properties"]) == ["body"] and any("25 个字段" in n for n in op.notes)
    query = [{"name": f"q{i}", "in": "query", "required": i == 24, "schema": {"type": "string"}} for i in range(25)]
    op = _op(_doc({"/x": {"get": {"parameters": query}}}), "GET /x")
    assert len(op.parameters["properties"]) == 20 and "q24" in op.parameters["properties"], "必填的要优先保住"
    assert any("q19" in n for n in op.notes)
    op = _op(_doc({"/x": {"get": {"parameters": [{**q, "required": True} for q in query]}}}), "GET /x")
    assert op.error == "必填参数有 25 个，超过 20 个上限"


def test_undeclared_placeholder_is_added_and_stray_path_param_is_dropped():
    op = _op(_doc({"/a/{id}": {"get": {"parameters": [{"name": "no", "in": "path", "schema": {"type": "string"}}]}}}), "GET /a/{id}")
    assert list(op.parameters["properties"]) == ["id"] and op.parameters["required"] == ["id"]
    assert any("no" in n for n in op.notes)


def test_same_operation_ids_get_distinct_names():
    long = "x" * 80
    doc = openapi_import.parse(_doc({"/a": {"get": {"operationId": long}}, "/b": {"get": {"operationId": long}}}))
    assert [len(op.name) for op in doc.operations] == [64, 64] and doc.operations[0].name != doc.operations[1].name


# ---------- 读不了的与恶意的文档 ----------

@pytest.mark.parametrize("content, fragment", [
    ("", "不是接口文档"),
    ("hello", "不是接口文档"),
    ("{\"a\": 1,}", "JSON 格式不对：第 1 行"),
    ("a: [1\nb: 2", "YAML 格式不对"),
    ("services: {web: {image: nginx}}", "版本声明"),
    ("openapi: 3.0.0\npaths: {}", "没有任何接口"),
    ("openapi: 3.0.0\npaths: " + "[" * 5000, "嵌套太深"),
    ("{\"openapi\":\"3.0.0\",\"paths\":" + "[" * 200000, "嵌套太深"),
    ("openapi: 3.0.0\nx: &a {k: 1}\npaths: {<<: *a}", "合并写法"),
    ("openapi: 3.0.0\nx: 2026-13-45\npaths: {/a: {}}", "读不了的值"),
    ("openapi: 3.0.0\nx: !!python/object/apply:os.system [id]\npaths: {/a: {}}", "YAML 格式不对"),
    ("openapi: 3.0.0\n#" + "x" * MAX_CONTENT_BYTES, "超过 1 MB"),
], ids=["空", "纯文本", "坏JSON", "坏YAML", "别的YAML", "没接口", "深嵌套YAML", "深嵌套JSON", "合并写法", "坏日期", "构造对象", "超大"])
def test_unreadable_documents_are_rejected(content, fragment):
    with pytest.raises(OpenApiError) as e:
        openapi_import.parse(content)
    assert fragment in str(e.value)


def test_bad_references_only_affect_their_own_operation():
    """外部引用一律不读（读了等于让平台替人访问任意地址）；互相引用的要停得下来；其他接口照常。"""
    schemas = {"Loop": {"$ref": "#/components/schemas/Loop"}, "Grow": {"allOf": [{"$ref": "#/components/schemas/Grow"}] * 3}}
    doc = openapi_import.parse(_doc({
        "/file": {"post": _body({"$ref": "http://169.254.169.254/latest#/X"})},
        "/none": {"post": _body({"$ref": "#/components/schemas/没有"})},
        "/loop": {"post": _body({"$ref": "#/components/schemas/Loop"})},
        "/grow": {"post": _body({"$ref": "#/components/schemas/Grow"})},
        "/ok": {"get": {}},
    }, components={"schemas": schemas}))
    errors = {op.path: op.error for op in doc.operations}
    assert "文档之外" in errors["/file"] and "找不到" in errors["/none"]
    assert "展开不完" in errors["/loop"] and "展开不完" in errors["/grow"] and errors["/ok"] is None


@pytest.mark.parametrize("junk", [None, 1, "x", [], [1], {"a": 1}, True, [[]], {"$ref": 5}, {"type": 5}, {"type": {}}, {"properties": [1]}])
def test_malformed_nodes_never_crash(junk):
    """文档是外部输入：该是对象的地方写成别的，要么跳过要么标错，不能 500。"""
    openapi_import.parse(_doc({
        "/a": junk, "/b": {"get": junk}, "/c": {"get": {"parameters": junk, "requestBody": junk, "tags": junk, "servers": junk, "summary": junk}},
        "/d": {"post": {"parameters": [junk, {"name": "q", "in": "query", "schema": junk, "description": junk}], "requestBody": {"content": junk}}},
        "/e": {"post": _body(junk)}, "/f": {"post": _body({"type": "object", "properties": {"x": junk}, "required": junk, "allOf": junk, "anyOf": junk})},
        "/g": {"post": _body({"type": "array", "items": junk, "enum": junk})},
    }, components={"securitySchemes": junk}, security=junk, info=junk))


def test_unstorable_characters_are_dropped_everywhere():
    """\\x00 写不进 PostgreSQL、残缺的代理对编不成 UTF-8：混在哪个字段里都不能让接口 500。"""
    bad = "a\x00b\ud83d"
    doc = openapi_import.parse(json.dumps({"openapi": "3.0.0", "info": {"title": bad, "version": bad}, "servers": [{"url": BASE + bad}], "paths": {
        "/x" + bad: {"post": {"operationId": bad, "summary": bad, "description": bad, "tags": [bad], "parameters": [
            {"name": bad, "in": "query", "description": bad, "schema": {"type": "string", "enum": [bad], "default": bad}},
        ], **_body({"type": "object", "required": [bad], "properties": {bad: {"type": "object", "title": bad, "properties": {bad: {"type": "string"}}}}})}},
        "/y": {"post": {"requestBody": {"content": {bad: {}}}}}, "/z": {"post": _body({"$ref": bad})}}}))
    text = json.dumps(asdict(doc), ensure_ascii=False)
    text.encode("utf-8")
    assert "\\u0000" not in text and len(doc.operations) == 3


def test_own_document_can_be_imported():
    """拿本平台自己的接口文档当真实样本：除了上传文件的，全部能导入。"""
    from app.main import app

    doc = openapi_import.parse(json.dumps(app.openapi()))
    bad = {op.error for op in doc.operations if op.error}
    assert len(doc.operations) > 200 and bad == {"请求体是 multipart/form-data，目前只支持 JSON"}


# ---------- 预览与导入接口 ----------

@pytest.fixture
def db():
    session = SessionLocal()
    yield session
    session.rollback()
    ids = [i for (i,) in session.query(Tool.id).filter(Tool.name.like(PREFIX + "%")).all()]
    session.query(ToolCall).filter(ToolCall.tool_id.in_(ids)).delete()
    session.query(Tool).filter(Tool.id.in_(ids)).delete()
    session.commit()
    session.close()


def _import(client, headers, names: dict[str, str], **extra):
    payload = {"content": PETS, "base_url": BASE, "group_name": "宠物商店", "auth": {"type": "bearer"}, "secret": "tok-123",
               "items": [{"key": k, "name": n} for k, n in names.items()], **extra}
    return client.post("/api/v1/tools/import/openapi", headers=headers, json=payload)


def test_preview_marks_taken_names_and_writes_nothing(client, auth_headers, db):
    content = PETS.replace("operationId: getPet", f"operationId: {PREFIX}_get")
    db.add(Tool(name=f"{PREFIX}_get", description="x", type="http", config={}))
    db.commit()
    before = db.query(Tool).count()
    r = client.post("/api/v1/tools/import/openapi/preview", headers=auth_headers, json={"content": content})
    assert r.status_code == 200, r.text
    taken = {op["name"]: op["name_taken"] for op in r.json()["operations"]}
    assert taken[f"{PREFIX}_get"] is True and taken["updatePet"] is False
    db.expire_all()
    assert db.query(Tool).count() == before


def test_preview_rejects_unreadable_document(client, auth_headers):
    r = client.post("/api/v1/tools/import/openapi/preview", headers=auth_headers, json={"content": "hello"})
    assert r.status_code == 400 and "不是接口文档" in r.json()["detail"]


def test_import_reports_each_item(client, auth_headers, db):
    db.add(Tool(name=f"{PREFIX}_taken", description="x", type="http", config={}))
    db.commit()
    r = _import(client, auth_headers, {
        "GET /pets/{petId}": f"{PREFIX}_get", "PUT /pets/{petId}": f"{PREFIX}_taken", "DELETE /pets/{petId}": f"{PREFIX}_get",
        "POST /pets/batch": "有中文", "POST /pets/photo": f"{PREFIX}_photo", "GET /nope": f"{PREFIX}_nope",
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert [(c["key"], c["name"]) for c in body["created"]] == [("GET /pets/{petId}", f"{PREFIX}_get")]
    reasons = {f["key"]: f["detail"] for f in body["failed"]}
    assert "已存在" in reasons["PUT /pets/{petId}"] and "重名" in reasons["DELETE /pets/{petId}"]
    assert "只能用字母" in reasons["POST /pets/batch"] and "multipart" in reasons["POST /pets/photo"] and "没有这个接口" in reasons["GET /nope"]

    row = db.get(Tool, body["created"][0]["id"])
    assert row.config["url"] == f"{BASE}/pets/{{petId}}" and row.config["allowed_hosts"] == ["api.pets.test"] and row.is_enabled
    assert row.auth == {"type": "bearer"} and row.secret_enc and "tok-123" not in row.secret_enc and row.group_name == "宠物商店"
    log = db.query(AuditLog).filter(AuditLog.action == "import", AuditLog.resource == "tool").order_by(AuditLog.id.desc()).first()
    assert log.detail == {"group": "宠物商店", "auth": "bearer", "tools": [f"{PREFIX}_get"]}, "审计里不能有凭据"
    # 重放一次：同名的不会再建一份
    again = _import(client, auth_headers, {"GET /pets/{petId}": f"{PREFIX}_get"}).json()
    assert again["created"] == [] and "已存在" in again["failed"][0]["detail"]


@pytest.mark.parametrize("extra, fragment", [
    ({"auth": {"type": "bearer"}, "secret": None}, "请填写凭据"),
    ({"auth": {"type": "none"}}, "没有选择鉴权方式"),
])
def test_import_checks_auth_before_anything(client, auth_headers, db, extra, fragment):
    r = _import(client, auth_headers, {"GET /pets/{petId}": f"{PREFIX}_a"}, **extra)
    assert r.status_code == 400 and fragment in r.json()["detail"]


@pytest.mark.parametrize("base_url, fragment", [
    ("", "写完整"), ("/v1", "写完整"), ("ftp://a.test", "写完整"), ("https://u:p@a.test", "账号密码"), ("https://a.test/?k=1", "不要带 ?"),
    ("https://{region}.a.test", "写完整"),
])
def test_import_rejects_bad_base_url(client, auth_headers, db, base_url, fragment):
    body = _import(client, auth_headers, {"GET /pets/{petId}": f"{PREFIX}_b"}, base_url=base_url).json()
    assert body["created"] == [] and fragment in body["failed"][0]["detail"]


def test_import_is_for_admin_and_developer_only(client):
    assert client.post("/api/v1/tools/import/openapi/preview", json={"content": PETS}).status_code == 401
    assert client.get("/api/v1/tools/groups").status_code == 401


def test_group_filter_and_description_search(client, auth_headers, db):
    group = f"{PREFIX}组"
    _import(client, auth_headers, {"GET /pets/{petId}": f"{PREFIX}_g1", "DELETE /pets/{petId}": f"{PREFIX}_g2"}, group_name=f" {group} ")
    assert {"name": group, "count": 2} in client.get("/api/v1/tools/groups", headers=auth_headers).json()
    r = client.get("/api/v1/tools", headers=auth_headers, params={"group_name": group}).json()
    assert {t["name"] for t in r["items"]} == {f"{PREFIX}_g1", f"{PREFIX}_g2"} and r["items"][0]["group_name"] == group
    r = client.get("/api/v1/tools", headers=auth_headers, params={"group_name": group, "q": "删一只"}).json()
    assert [t["name"] for t in r["items"]] == [f"{PREFIX}_g2"]


# ---------- 按位置发请求 ----------

@pytest.fixture
def sent(monkeypatch) -> list[httpx.Request]:
    requests: list[httpx.Request] = []
    real = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"ok": True})

    monkeypatch.setattr(executor.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    return requests


def _run(op: openapi_import.Operation, args: dict, headers: dict | None = None) -> dict:
    tool = Tool(name="t", type="http", is_enabled=True, timeout=5, description="", config={
        "url": BASE + op.path, "method": op.method, "headers": headers or {}, "allowed_hosts": ["api.pets.test"],
        "parameters": op.parameters, "degraded_params": op.degraded_params})
    return asyncio.run(executor.execute_tool(tool, args, ToolCallContext(tool=tool, source="debug")))


def test_request_puts_every_parameter_in_its_place(sent):
    assert _run(_op(PETS, "GET /pets/{petId}"), {"petId": 7, "X_Trace_Id": "t1", "fields": '["a","b c"]'}, {"x-trace-id": "old"}) == {"ok": True}
    [req] = sent
    assert str(req.url) == f"{BASE}/pets/7?fields=a&fields=b%20c" or str(req.url) == f"{BASE}/pets/7?fields=a&fields=b+c"
    assert req.headers.get_list("x-trace-id") == ["t1"], "同一个请求头不能以两种大小写各发一份"
    assert req.content == b""


def test_request_body_is_restored_to_real_json(sent):
    _run(_op(PETS, "PUT /pets/{petId}"), {"petId": 7, "body_petId": "ext", "name": "旺财", "tags": '["a"]', "owner": '{"phone": "1"}'})
    _run(_op(PETS, "POST /pets/batch"), {"body": '[{"name": "x"}]'})
    _run(_op(PETS, "DELETE /pets/{petId}"), {"petId": 7})
    # 模型写的不是合法 JSON、或嵌套深到解析不了：原样发出去让对方判错，不能让对话中断
    for text in ("旺财", "[" * 200000):
        _run(_op(PETS, "POST /pets/batch"), {"body": text})
        assert json.loads(sent.pop().content) == text
    assert json.loads(sent[0].content) == {"petId": "ext", "name": "旺财", "tags": ["a"], "owner": {"phone": "1"}}
    assert json.loads(sent[1].content) == [{"name": "x"}]
    assert sent[2].content == b"" and str(sent[2].url) == f"{BASE}/pets/7", "没有请求体的接口不该多发一个 {}"


@pytest.mark.parametrize("value, path", [("a/../../admin", "/v1/f/a%2F..%2F..%2Fadmin"), ("x?y=1#z", "/v1/f/x%3Fy%3D1%23z"), ("中 文", "/v1/f/%E4%B8%AD%20%E6%96%87")])
def test_path_value_cannot_escape_its_segment(sent, value, path):
    """路径参数是模型填的：带斜杠、问号也只能待在自己那一段里，打不到别的接口。"""
    _run(_op(_doc({"/f/{name}": {"get": {}}}), "GET /f/{name}"), {"name": value})
    assert sent[0].url.raw_path.decode() == path and sent[0].url.host == "api.pets.test"


@pytest.mark.parametrize("value", ["..", ".", "", " "])
def test_path_value_that_changes_the_address_is_refused(sent, value):
    out = _run(_op(_doc({"/f/{name}/x": {"get": {}}}), "GET /f/{name}/x"), {"name": value})
    assert "不能用在地址里" in out["error"] and sent == []


def test_model_cannot_change_the_host(sent):
    """占位符只在路径里生效；写在主机名里的不替换，过不了目标地址白名单。"""
    tool = Tool(name="t", type="http", is_enabled=True, timeout=5, description="", config={
        "url": "https://{host}/x", "method": "GET", "allowed_hosts": ["a.test"],
        "parameters": {"properties": {"host": {"type": "string", "location": "path"}}, "required": ["host"]}})
    out = asyncio.run(executor.execute_tool(tool, {"host": "a.test"}, ToolCallContext(tool=tool, source="debug")))
    assert out.get("denied") is True and sent == []


def test_old_rule_is_unchanged_when_no_location_is_declared(sent):
    """没写位置的老工具：GET 全进查询参数（地址里自带的保留），其他方法全进请求体，没有参数也发 {}。"""
    params = {"properties": {"city": {"type": "string"}, "ok": {"type": "boolean"}}}
    for method in ("GET", "POST"):
        tool = Tool(name="t", type="http", is_enabled=True, timeout=5, description="", config={
            "url": "https://a.test/x?v=1", "method": method, "allowed_hosts": ["a.test"], "parameters": params})
        asyncio.run(executor.execute_tool(tool, {"city": "杭州", "ok": True}, ToolCallContext(tool=tool, source="debug")))
        asyncio.run(executor.execute_tool(tool, {}, ToolCallContext(tool=tool, source="debug")))
    get, get_empty, post, post_empty = sent
    assert dict(get.url.params) == {"v": "1", "city": "杭州", "ok": "true"} and dict(get_empty.url.params) == {"v": "1"}
    assert json.loads(post.content) == {"city": "杭州", "ok": True} and dict(post.url.params) == {"v": "1"}
    assert post_empty.content == b"{}"


# ---------- 表单保存时的校验 ----------

@pytest.mark.parametrize("prop, required, extra, fragment", [
    ({"type": "string", "location": "path"}, True, {}, "没有对应的 {p}"),
    ({"type": "string", "location": "path", "remote_name": "id"}, False, {}, "路径参数必须是必填"),
    ({"type": "string", "location": "header", "remote_name": "X-Token"}, False, {}, "请在鉴权里配置凭据"),
    ({"type": "string", "location": "cookie"}, False, {}, "location"),
    ({"type": "integer"}, False, {"degraded_params": ["p"]}, "degraded_params"),
    ({"type": "string"}, False, {"degraded_params": [{"a": 1}]}, "degraded_params"),
])
def test_saving_a_tool_checks_locations(client, auth_headers, prop, required, extra, fragment):
    r = client.post("/api/v1/tools", headers=auth_headers, json={"name": f"{PREFIX}_bad", "description": "x", "type": "http", "config": {
        "url": "https://a.test/x/{id}", "parameters": {"properties": {"p": prop}, "required": ["p"] if required else []}, **extra}})
    assert r.status_code == 422 and fragment in r.json()["detail"][0]["msg"]


@pytest.mark.parametrize("name", ["config", "self", "_x"])
def test_saving_a_tool_rejects_names_that_lose_values(client, auth_headers, name):
    r = client.post("/api/v1/tools", headers=auth_headers, json={"name": f"{PREFIX}_bad", "description": "x", "type": "http", "config": {
        "url": "https://a.test/x", "parameters": {"properties": {name: {"type": "string"}}}}})
    assert r.status_code == 422 and name in r.json()["detail"][0]["msg"]
