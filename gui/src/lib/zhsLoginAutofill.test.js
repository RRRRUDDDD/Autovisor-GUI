import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import autofillSource from '../../../resources/scripts/zhs_login_autofill.js?raw';

const runAutofill = (cfg) => {
  const fn = new Function(`return (${autofillSource});`)();
  return fn(cfg);
};

const origOffsetWidth = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'offsetWidth');
const origOffsetHeight = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'offsetHeight');

function mockVisibilityMetrics() {
  const isShown = (el) => {
    let cur = el;
    while (cur && cur.nodeType === 1) {
      if (cur.hidden) return false;
      const st = window.getComputedStyle(cur);
      if (st.display === 'none' || st.visibility === 'hidden') return false;
      cur = cur.parentElement;
    }
    return true;
  };
  Object.defineProperty(HTMLElement.prototype, 'offsetWidth', {
    configurable: true,
    get() {
      return isShown(this) ? 120 : 0;
    },
  });
  Object.defineProperty(HTMLElement.prototype, 'offsetHeight', {
    configurable: true,
    get() {
      return isShown(this) ? 32 : 0;
    },
  });
}

function restoreVisibilityMetrics() {
  if (origOffsetWidth) {
    Object.defineProperty(HTMLElement.prototype, 'offsetWidth', origOffsetWidth);
  } else {
    delete HTMLElement.prototype.offsetWidth;
  }
  if (origOffsetHeight) {
    Object.defineProperty(HTMLElement.prototype, 'offsetHeight', origOffsetHeight);
  } else {
    delete HTMLElement.prototype.offsetHeight;
  }
}

beforeEach(() => {
  document.body.innerHTML = '';
  mockVisibilityMetrics();
});

afterEach(() => {
  document.body.innerHTML = '';
  restoreVisibilityMetrics();
});

describe('zhs_login_autofill.js', () => {
  it('fills studentId on 2026-12 login page where student input reuses name="username" and rerenders after tab/school switch', async () => {
    document.body.innerHTML = `
      <div class="login-tabs">
        <div id="tab-1.1" class="el-tabs__item is-active">账号登录</div>
        <div id="tab-2" class="el-tabs__item">学号登录</div>
        <div id="tab-3" class="el-tabs__item">扫码</div>
      </div>
      <div id="form-host">
        <input type="text" name="username" placeholder="请输入手机号或用户名" autocomplete="username" class="el-input__inner" />
        <input type="password" name="password" placeholder="请输入密码" class="el-input__inner" />
      </div>
      <label class="el-checkbox">
        <input type="checkbox" class="el-checkbox__original" />
      </label>
      <div class="btn-block__grandient_login info">登录</div>
    `;

    const tab1 = document.getElementById('tab-1.1');
    const tab2 = document.getElementById('tab-2');
    const host = document.getElementById('form-host');
    const submitBtn = document.querySelector('.btn-block__grandient_login');

    let pickedSchool = '';
    let submittedCount = 0;
    submitBtn.addEventListener('click', () => {
      submittedCount += 1;
    });

    const renderStudentForm = (rerenderKey) => {
      host.innerHTML = `
        <div class="el-select">
          <div class="el-select__wrapper">
            <input type="text" name="school" class="el-select__input" autocomplete="off" />
          </div>
          <ul class="el-select-dropdown" style="display: none"></ul>
        </div>
        <input data-key="${rerenderKey}" type="text" name="username" placeholder="请输入您的学号" autocomplete="username" class="el-input__inner" />
        <input type="password" name="password" placeholder="请输入密码" class="el-input__inner" />
      `;
      const wrapper = host.querySelector('.el-select__wrapper');
      const schInput = host.querySelector('input.el-select__input');
      const dropdown = host.querySelector('.el-select-dropdown');
      wrapper.addEventListener('click', () => {
        dropdown.style.display = 'block';
      });
      schInput.addEventListener('input', () => {
        dropdown.innerHTML = `<li class="el-select-dropdown__item">${schInput.value}</li>`;
        const item = dropdown.querySelector('.el-select-dropdown__item');
        item.addEventListener('click', () => {
          pickedSchool = item.textContent;
          dropdown.style.display = 'none';
          // Simulate Vue remounting the student ID input after picking a school
          const oldInput = host.querySelector('input[placeholder="请输入您的学号"]');
          const freshInput = oldInput.cloneNode(true);
          freshInput.dataset.key = 'after-school';
          oldInput.replaceWith(freshInput);
          freshInput.addEventListener('input', updateBtnState);
          host.querySelector('input[type="password"]').addEventListener('input', updateBtnState);
          updateBtnState();
        });
      });
    };

    const updateBtnState = () => {
      const sid = host.querySelector('input[placeholder="请输入您的学号"]')?.value || '';
      const pwd = host.querySelector('input[type="password"]')?.value || '';
      if (pickedSchool && sid && pwd) {
        submitBtn.classList.remove('info');
        submitBtn.classList.add('primary');
      }
    };

    tab2.addEventListener('click', () => {
      // Simulate async Vue tab transition so tab-1.1 username input is briefly still present
      setTimeout(() => {
        tab1.classList.remove('is-active');
        tab2.classList.add('is-active');
        renderStudentForm('initial');
      }, 40);
    });

    const result = await runAutofill({
      mode: 'student',
      schoolName: '清华大学',
      studentId: '20240088',
      password: 'secret-password',
    });

    expect(result).toEqual({
      ok: true,
      page: 'new',
      mode: 'student',
      schoolPicked: true,
      submitted: true,
    });
    expect(pickedSchool).toBe('清华大学');
    const studentInput = host.querySelector('input[data-key="after-school"]');
    expect(studentInput.value).toBe('20240088');
    expect(host.querySelector('input[type="password"]').value).toBe('secret-password');
    expect(document.querySelector('input.el-checkbox__original').checked).toBe(true);
    expect(submittedCount).toBe(1);
  });

  it('keeps compatibility with legacy new-page input[name="unid"] and fallback username without Chinese placeholder', async () => {
    document.body.innerHTML = `
      <div class="login-tabs">
        <div id="tab-2" class="el-tabs__item is-active">学号登录</div>
      </div>
      <div class="el-select">
        <div class="el-select__wrapper">
          <input type="text" name="school" class="el-select__input" />
        </div>
      </div>
      <input type="text" name="unid" placeholder="ID" class="el-input__inner" />
      <input type="password" name="password" class="el-input__inner" />
      <div class="btn-block__grandient_login primary">登录</div>
    `;

    const legacyRes = await runAutofill({
      mode: 'student',
      schoolName: '',
      studentId: '20230001',
      password: 'pw1',
    });
    expect(legacyRes.ok).toBe(true);
    expect(document.querySelector('input[name="unid"]').value).toBe('20230001');
    expect(document.querySelector('input[type="password"]').value).toBe('pw1');

    // Also verify fallback when neither name="unid" nor "学号" placeholder exists
    document.querySelector('input[name="unid"]').setAttribute('name', 'username');
    document.querySelector('input[name="username"]').value = '';
    const fallbackRes = await runAutofill({
      mode: 'student',
      schoolName: '',
      studentId: '20250002',
      password: 'pw2',
    });
    expect(fallbackRes.ok).toBe(true);
    expect(document.querySelector('input[name="username"]').value).toBe('20250002');
    expect(document.querySelector('input.el-select__input').value).toBe('');
  });

  it('fills phone/account login mode on new page without regressing', async () => {
    document.body.innerHTML = `
      <div class="login-tabs">
        <div id="tab-1.1" class="el-tabs__item is-active">账号登录</div>
        <div id="tab-2" class="el-tabs__item">学号登录</div>
      </div>
      <input type="text" name="username" placeholder="请输入手机号或用户名" class="el-input__inner" />
      <input type="password" name="password" class="el-input__inner" />
      <label class="el-checkbox">
        <input type="checkbox" class="el-checkbox__original" />
      </label>
      <div class="btn-block__grandient_login primary">登录</div>
    `;

    let clicked = 0;
    document.querySelector('.btn-block__grandient_login').addEventListener('click', () => {
      clicked += 1;
    });

    const result = await runAutofill({
      mode: 'phone',
      username: '13800138000',
      password: 'phone-password',
    });

    expect(result).toEqual({
      ok: true,
      page: 'new',
      mode: 'phone',
      submitted: true,
    });
    expect(document.querySelector('input[name="username"]').value).toBe('13800138000');
    expect(document.querySelector('input[type="password"]').value).toBe('phone-password');
    expect(document.querySelector('input.el-checkbox__original').checked).toBe(true);
    expect(clicked).toBe(1);
  });
});
