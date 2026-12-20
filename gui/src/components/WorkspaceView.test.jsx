import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import WorkspaceView from './WorkspaceView';
import { defaultConfig } from '../lib/configModel';

afterEach(() => {
  cleanup();
  window.localStorage.clear();
});

const sampleCourses = [
  {
    id: 'c1',
    title: '高等数学',
    url: 'https://studyvideoh5.zhihuishu.com/stuStudy?recruitAndCourseId=1',
    enabled: true,
    teacher: '李教授',
    school: '示例大学',
    progress: '40%',
    courseType: '智慧共享课',
  },
  {
    id: 'c2',
    title: '大学英语',
    url: 'https://fusioncourseh5.zhihuishu.com/stuStudy?recruitAndCourseId=2',
    enabled: false,
    teacher: '王老师',
    school: '示例大学',
    progress: '100%',
    courseType: '融合共享课',
  },
];

describe('WorkspaceView', () => {
  it('filters courses, toggles selection, reorders, removes, and invokes checkCourse/startStudy', () => {
    let cfg = { ...defaultConfig(), courses: sampleCourses };
    const onChangeConfig = vi.fn((updater) => {
      cfg = typeof updater === 'function' ? updater(cfg) : updater;
    });
    const onCheckCourse = vi.fn();
    const onStartStudy = vi.fn();

    const { rerender } = render(
      <WorkspaceView
        config={cfg}
        onChangeConfig={onChangeConfig}
        runtime={{ cookieExists: true }}
        runState={{ status: 'idle' }}
        onCheckCourse={onCheckCourse}
        onStartStudy={onStartStudy}
        onReturnToProgress={vi.fn()}
      />
    );

    expect(screen.getByText('已选 1 / 共 2')).toBeTruthy();

    // Search narrows visible list
    fireEvent.change(screen.getByLabelText('搜索课程'), { target: { value: '英语' } });
    expect(screen.getByText('大学英语')).toBeTruthy();
    expect(screen.queryByText('高等数学')).toBeNull();

    // Clear search and select all
    fireEvent.change(screen.getByLabelText('搜索课程'), { target: { value: '' } });
    fireEvent.click(screen.getByRole('button', { name: '全选' }));
    expect(cfg.courses.every((c) => c.enabled)).toBe(true);

    rerender(
      <WorkspaceView
        config={cfg}
        onChangeConfig={onChangeConfig}
        runtime={{ cookieExists: true }}
        runState={{ status: 'idle' }}
        onCheckCourse={onCheckCourse}
        onStartStudy={onStartStudy}
        onReturnToProgress={vi.fn()}
      />
    );

    // Move first course down
    const moveDownBtns = screen.getAllByTitle('下移顺序');
    fireEvent.click(moveDownBtns[0]);
    expect(cfg.courses[0].id).toBe('c2');

    // Trigger read-only course check
    const checkBtns = screen.getAllByTitle('只读检测此课程目录结构');
    fireEvent.click(checkBtns[0]);
    expect(onCheckCourse).toHaveBeenCalledTimes(1);

    // Start study button enabled
    fireEvent.click(screen.getByRole('button', { name: /开始刷课/ }));
    expect(onStartStudy).toHaveBeenCalledTimes(1);
  });

  it('updates speed and time presets and omits redundant switch callouts', () => {
    let cfg = {
      ...defaultConfig(),
      courses: [sampleCourses[0]],
      reviewMode: true,
      shutdownOnComplete: true,
      limitMaxTime: 0,
    };
    const onChangeConfig = vi.fn((updater) => {
      cfg = typeof updater === 'function' ? updater(cfg) : updater;
    });

    render(
      <WorkspaceView
        config={cfg}
        onChangeConfig={onChangeConfig}
        runtime={{}}
        runState={{ status: 'idle' }}
        onStartStudy={vi.fn()}
        onReturnToProgress={vi.fn()}
      />
    );

    expect(
      screen.getByText('忽略已完成状态重播视频，循环刷满每日习惯分（建议限时 25–30 分钟）')
    ).toBeTruthy();
    expect(screen.queryByRole('button', { name: '设为 30 分钟' })).toBeNull();
    expect(screen.queryByText(/当前时长限制为「不限」/)).toBeNull();
    expect(screen.queryByText(/期间可在运行监控页随时取消/)).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: '1.5x' }));
    expect(cfg.limitSpeed).toBe(1.5);

    fireEvent.click(screen.getByRole('button', { name: '30分' }));
    expect(cfg.limitMaxTime).toBe(30);
  });

  it('switches study mode via segmented radiogroup, hides video-only controls in quiz-only mode, and updates CTA copy', () => {
    let cfg = {
      ...defaultConfig(),
      courses: [sampleCourses[0]],
      reviewMode: true,
      quizOnlyMode: false,
    };
    const onChangeConfig = vi.fn((updater) => {
      cfg = typeof updater === 'function' ? updater(cfg) : updater;
    });

    const { rerender } = render(
      <WorkspaceView
        config={cfg}
        onChangeConfig={onChangeConfig}
        runtime={{}}
        runState={{ status: 'idle' }}
        onStartStudy={vi.fn()}
        onReturnToProgress={vi.fn()}
      />
    );

    expect(screen.getByRole('button', { name: /开始复习刷分/ })).toBeTruthy();
    expect(screen.getByLabelText('播放倍速')).toBeTruthy();

    fireEvent.click(screen.getByRole('radio', { name: '仅做题' }));
    expect(cfg.quizOnlyMode).toBe(true);
    expect(cfg.reviewMode).toBe(false);

    rerender(
      <WorkspaceView
        config={cfg}
        onChangeConfig={onChangeConfig}
        runtime={{}}
        runState={{ status: 'idle' }}
        onStartStudy={vi.fn()}
        onReturnToProgress={vi.fn()}
      />
    );

    expect(screen.getByRole('button', { name: /开始做题检测/ })).toBeTruthy();
    expect(screen.getByText(/将按顺序检测 1 门课程的作业与考试 · 跳过刷课/)).toBeTruthy();
    expect(screen.queryByLabelText('播放倍速')).toBeNull();

    fireEvent.click(screen.getByRole('radio', { name: '复习刷分' }));
    expect(cfg.reviewMode).toBe(true);
    expect(cfg.quizOnlyMode).toBe(false);
    expect(cfg.limitMaxTime).toBe(30);
  });

  it('restores previous limitMaxTime when switching from review mode back to standard mode', () => {
    let cfg = {
      ...defaultConfig(),
      courses: [sampleCourses[0]],
      reviewMode: false,
      quizOnlyMode: false,
      limitMaxTime: 0,
    };
    const onChangeConfig = vi.fn((updater) => {
      cfg = typeof updater === 'function' ? updater(cfg) : updater;
    });
    const renderView = (rerenderFn) =>
      rerenderFn(
        <WorkspaceView
          config={cfg}
          onChangeConfig={onChangeConfig}
          runtime={{}}
          runState={{ status: 'idle' }}
          onStartStudy={vi.fn()}
          onReturnToProgress={vi.fn()}
        />
      );

    const { rerender } = render(
      <WorkspaceView
        config={cfg}
        onChangeConfig={onChangeConfig}
        runtime={{}}
        runState={{ status: 'idle' }}
        onStartStudy={vi.fn()}
        onReturnToProgress={vi.fn()}
      />
    );

    // Standard (0) -> Review (30) -> Standard (0)
    fireEvent.click(screen.getByRole('radio', { name: '复习刷分' }));
    expect(cfg.limitMaxTime).toBe(30);
    renderView(rerender);

    fireEvent.click(screen.getByRole('radio', { name: '标准学习' }));
    expect(cfg.reviewMode).toBe(false);
    expect(cfg.limitMaxTime).toBe(0);
    renderView(rerender);

    // Standard (45) -> Review (30) -> QuizOnly -> Standard (45)
    fireEvent.click(screen.getByRole('button', { name: '45分' }));
    expect(cfg.limitMaxTime).toBe(45);
    renderView(rerender);

    fireEvent.click(screen.getByRole('radio', { name: '复习刷分' }));
    expect(cfg.limitMaxTime).toBe(30);
    renderView(rerender);

    fireEvent.click(screen.getByRole('radio', { name: '仅做题' }));
    expect(cfg.limitMaxTime).toBe(45);
    renderView(rerender);

    fireEvent.click(screen.getByRole('radio', { name: '标准学习' }));
    expect(cfg.limitMaxTime).toBe(45);
  });

  it('restores limitMaxTime immediately when leaving review mode for quiz-only mode and across restarts', () => {
    let cfg = {
      ...defaultConfig(),
      courses: [sampleCourses[0]],
      reviewMode: true,
      quizOnlyMode: false,
      limitMaxTime: 30,
    };
    const onChangeConfig = vi.fn((updater) => {
      cfg = typeof updater === 'function' ? updater(cfg) : updater;
    });

    const first = render(
      <WorkspaceView
        config={cfg}
        onChangeConfig={onChangeConfig}
        runtime={{}}
        runState={{ status: 'idle' }}
        onStartStudy={vi.fn()}
        onReturnToProgress={vi.fn()}
      />
    );

    // Leaving review (30) -> quizOnly immediately resets leaked 30-minute default to 0
    fireEvent.click(screen.getByRole('radio', { name: '仅做题' }));
    expect(cfg.quizOnlyMode).toBe(true);
    expect(cfg.reviewMode).toBe(false);
    expect(cfg.limitMaxTime).toBe(0);
    first.unmount();

    // Simulate app restart while in quizOnly mode, then switching to standard
    render(
      <WorkspaceView
        config={cfg}
        onChangeConfig={onChangeConfig}
        runtime={{}}
        runState={{ status: 'idle' }}
        onStartStudy={vi.fn()}
        onReturnToProgress={vi.fn()}
      />
    );
    fireEvent.click(screen.getByRole('radio', { name: '标准学习' }));
    expect(cfg.quizOnlyMode).toBe(false);
    expect(cfg.reviewMode).toBe(false);
    expect(cfg.limitMaxTime).toBe(0);
  });

  it('persists pre-review limitMaxTime across app restarts even after editing review duration', () => {
    let cfg = {
      ...defaultConfig(),
      courses: [sampleCourses[0]],
      reviewMode: false,
      quizOnlyMode: false,
      limitMaxTime: 45,
    };
    const onChangeConfig = vi.fn((updater) => {
      cfg = typeof updater === 'function' ? updater(cfg) : updater;
    });

    const first = render(
      <WorkspaceView
        config={cfg}
        onChangeConfig={onChangeConfig}
        runtime={{}}
        runState={{ status: 'idle' }}
        onStartStudy={vi.fn()}
        onReturnToProgress={vi.fn()}
      />
    );

    fireEvent.click(screen.getByRole('radio', { name: '复习刷分' }));
    expect(cfg.limitMaxTime).toBe(30);
    first.rerender(
      <WorkspaceView
        config={cfg}
        onChangeConfig={onChangeConfig}
        runtime={{}}
        runState={{ status: 'idle' }}
        onStartStudy={vi.fn()}
        onReturnToProgress={vi.fn()}
      />
    );

    // User customizes review duration to 25 minutes, then restarts app
    fireEvent.click(screen.getByRole('button', { name: '25分' }));
    expect(cfg.limitMaxTime).toBe(25);
    first.unmount();

    // Fresh mount with no shared ref (simulates full app restart)
    render(
      <WorkspaceView
        config={cfg}
        onChangeConfig={onChangeConfig}
        runtime={{}}
        runState={{ status: 'idle' }}
        onStartStudy={vi.fn()}
        onReturnToProgress={vi.fn()}
      />
    );

    fireEvent.click(screen.getByRole('radio', { name: '标准学习' }));
    expect(cfg.reviewMode).toBe(false);
    expect(cfg.limitMaxTime).toBe(45);
  });

  it('resets default 30-minute review limit back to 0 when app starts in review mode and switches to standard', () => {
    let cfg = {
      ...defaultConfig(),
      courses: [sampleCourses[0]],
      reviewMode: true,
      quizOnlyMode: false,
      limitMaxTime: 30,
    };
    const onChangeConfig = vi.fn((updater) => {
      cfg = typeof updater === 'function' ? updater(cfg) : updater;
    });

    render(
      <WorkspaceView
        config={cfg}
        onChangeConfig={onChangeConfig}
        runtime={{}}
        runState={{ status: 'idle' }}
        onStartStudy={vi.fn()}
        onReturnToProgress={vi.fn()}
      />
    );

    fireEvent.click(screen.getByRole('radio', { name: '标准学习' }));
    expect(cfg.reviewMode).toBe(false);
    expect(cfg.limitMaxTime).toBe(0);
  });

  it('keeps 已完成 for non-AI-smart courses at 100% and splits 资源已完成 + mastery for AI-smart courses detected by URL', () => {
    const cfg = {
      ...defaultConfig(),
      courses: [
        sampleCourses[1], // 融合共享课 at 100%
        {
          id: 'ai-1',
          title: '人工智能基础',
          url: 'https://ai-smart-course-student-pro.zhihuishu.com/learnPage?courseId=99',
          enabled: false,
          teacher: '陈老师',
          school: '示例大学',
          progress: '100%',
          courseType: '智慧课', // custom label, still detected as ai-smart by URL key
        },
      ],
    };

    render(
      <WorkspaceView
        config={cfg}
        onChangeConfig={vi.fn()}
        runtime={{}}
        runState={{ status: 'idle' }}
        onStartStudy={vi.fn()}
        onReturnToProgress={vi.fn()}
      />
    );

    // Non-AI-smart course keeps 已完成
    expect(screen.getByText('已完成')).toBeTruthy();
    // AI-smart course (by URL key) shows 资源已完成 + mastery badge
    expect(screen.getByText('资源已完成')).toBeTruthy();
    expect(screen.getByText('掌握度未知')).toBeTruthy();
  });
});
