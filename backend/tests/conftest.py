import os
import tempfile

import pytest

# 必须在测试模块导入 app 之前设置，避免测试任务写入用户的正式本地数据库。
os.environ["VTW_DATA_DIR"] = tempfile.mkdtemp(prefix="vtw-tests-")
os.environ["VTW_WORKER_ENABLED"] = "false"
os.environ["VTW_ACCOUNT_GATE_ENABLED"] = "0"
# 提交入口会检查「有没有配 Key」；这里给个假 Key，真实调用一律被下面的假 provider 挡住
os.environ["VTW_DEEPSEEK_API_KEY"] = "sk-test"


@pytest.fixture(autouse=True)
def stub_summary_provider(monkeypatch):
    """测试一律用假模型：不产生真实调用，也不依赖本机是否配了 Key。

    需要断言提示词或失败分支的用例，在自己的测试体里再 monkeypatch 一次即可覆盖它。
    """

    from app.application import worker as worker_module
    from app.infrastructure.deepseek import Completion

    class _StubProvider:
        def complete(self, system: str, user: str, *, max_tokens: int, temperature=0.3):
            titles = [line.strip() for line in user.splitlines() if line.strip().startswith("## ")]
            if not titles:
                # 分段提要这类没有章节骨架的提示词，回一个要点列表就够
                return Completion(text="[00:00] 测试要点", prompt_tokens=1, completion_tokens=1)
            filler = "这是占位内容，用于满足长度校验，真实场景里由模型生成。" * 3
            body = "\n".join(f"{title}\n{filler}" for title in titles)
            return Completion(text=body, prompt_tokens=1, completion_tokens=1)

    # 接受任意参数：真实现会带一个 session（用来读设置里保存的 Key），这里不关心
    monkeypatch.setattr(
        worker_module, "build_summary_client", lambda *_args, **_kwargs: _StubProvider()
    )


@pytest.fixture(autouse=True)
def stub_decision_model(monkeypatch):
    """测试里「规则没辙时请模型挑下一步」这条后手不联网。

    返回空串表示模型没给出可用动作，调用方会原地回落到规则表——这正是默认行为。
    需要断言接管结果的用例，在自己的测试体里再 monkeypatch 一次即可覆盖它。
    """

    from app.application import worker as worker_module

    monkeypatch.setattr(worker_module, "_ask_summary_model", lambda *_args, **_kwargs: "")


@pytest.fixture(autouse=True)
def stub_browser_helper(monkeypatch):
    """测试里不真的开浏览器。

    「自动获取访问权限」和「用浏览器读作品页」都会拉起真实的浏览器窗口，测试里一律
    按「没成」处理。需要断言这两条路的用例，在自己的测试体里再 monkeypatch 一次。
    「本机有没有浏览器」按有处理，免得结果随测试机上装没装 Chrome/Edge 而变。
    """

    from app.application import worker as worker_module
    from app.infrastructure.browser_login import BrowserLoginError

    def _no_browser(*_args, **_kwargs):
        raise BrowserLoginError("测试里不开浏览器")

    monkeypatch.setattr(worker_module, "acquire_guest_credentials", _no_browser)
    monkeypatch.setattr(worker_module, "fetch_note_via_browser", _no_browser)
    monkeypatch.setattr(worker_module, "browser_available", lambda: True)


@pytest.fixture(autouse=True)
def stub_logged_in_account(monkeypatch):
    """测试默认视为「已登录」：登录门本身由 tests/test_account_api.py 覆盖。

    没有这道桩，每个提交任务的用例都得先造一份登录态，噪音远大于收益。
    """

    from app.api import account as account_module

    monkeypatch.setattr(account_module, "read_token", lambda: "test-token")


@pytest.fixture(autouse=True)
def stub_open_quota(monkeypatch):
    """测试默认视为「额度充足」：付费门本身由 tests/test_quota_gate.py 覆盖。

    没有这道桩，每个提交任务的用例都会真的去连账号服务端。
    """

    from app.api import account as account_module

    monkeypatch.setattr(
        account_module.account_api,
        "quota_check",
        lambda *_args, **_kwargs: {"allowed": True, "reason": "", "mode": "unlimited"},
    )
    monkeypatch.setattr(
        account_module.account_api,
        "quota_spend",
        lambda *_args, **_kwargs: {"allowed": True},
    )
