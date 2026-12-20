import { useEffect, useRef, useState } from 'react';
import { Download, RefreshCw, Trash2 } from 'lucide-react';
import Button from '../../ui/Button';

export default function QuestionCacheBar({
  taskRunning,
  onExportQuestionCache,
  onImportQuestionCache,
  onClearQuestionCache,
}) {
  const [cacheBusy, setCacheBusy] = useState(false);
  const [cacheResult, setCacheResult] = useState(null);
  const [confirmClearCache, setConfirmClearCache] = useState(false);
  const mountedRef = useRef(true);
  const reqSeqRef = useRef(0);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const handleExportCache = async () => {
    if (!onExportQuestionCache) return;
    const seq = ++reqSeqRef.current;
    setCacheBusy(true);
    setConfirmClearCache(false);
    setCacheResult(null);
    try {
      const path = await onExportQuestionCache();
      if (!mountedRef.current || reqSeqRef.current !== seq) return;
      setCacheResult(
        path
          ? { type: 'success', message: `题库缓存已导出到 ${path}` }
          : { type: 'info', message: '已取消导出' }
      );
    } catch (err) {
      if (!mountedRef.current || reqSeqRef.current !== seq) return;
      setCacheResult({
        type: 'error',
        message: err?.message || String(err) || '导出题库缓存失败',
      });
    } finally {
      if (mountedRef.current && reqSeqRef.current === seq) {
        setCacheBusy(false);
      }
    }
  };

  const handleImportCache = async () => {
    if (!onImportQuestionCache) return;
    const seq = ++reqSeqRef.current;
    setCacheBusy(true);
    setConfirmClearCache(false);
    setCacheResult(null);
    try {
      const result = await onImportQuestionCache();
      if (!mountedRef.current || reqSeqRef.current !== seq) return;
      if (!result) {
        setCacheResult({ type: 'info', message: '已取消导入' });
      } else {
        const zhidao = result.zhidao_questions ?? result.zhidaoQuestions;
        const ai = result.ai_questions ?? result.aiQuestions;
        const parts = [
          zhidao != null ? `知到题 ${zhidao} 条` : '',
          ai != null ? `AI 题 ${ai} 条` : '',
        ].filter(Boolean);
        setCacheResult({
          type: 'success',
          message: parts.length ? `题库缓存导入完成：${parts.join('，')}` : '题库缓存导入完成',
        });
      }
    } catch (err) {
      if (!mountedRef.current || reqSeqRef.current !== seq) return;
      setCacheResult({
        type: 'error',
        message: err?.message || String(err) || '导入题库缓存失败',
      });
    } finally {
      if (mountedRef.current && reqSeqRef.current === seq) {
        setCacheBusy(false);
      }
    }
  };

  const handleClearCache = async () => {
    if (!onClearQuestionCache) return;
    const seq = ++reqSeqRef.current;
    setCacheBusy(true);
    setConfirmClearCache(false);
    setCacheResult(null);
    try {
      const result = await onClearQuestionCache();
      if (!mountedRef.current || reqSeqRef.current !== seq) return;
      const zhidao = Number(result?.zhidao_questions || 0);
      const ai = Number(result?.ai_questions || 0);
      const jsonFiles = Number(result?.json_files || 0);
      const parts = [
        zhidao > 0 ? `知到题 ${zhidao} 条` : '',
        ai > 0 ? `AI 题 ${ai} 条` : '',
        jsonFiles > 0 ? `快照文件 ${jsonFiles} 个` : '',
      ].filter(Boolean);
      setCacheResult(
        parts.length
          ? { type: 'success', message: `题库缓存已清理：${parts.join('，')}` }
          : { type: 'info', message: '题库缓存已为空，无需清理' }
      );
    } catch (err) {
      if (!mountedRef.current || reqSeqRef.current !== seq) return;
      setCacheResult({
        type: 'error',
        message: err?.message || String(err) || '清理题库缓存失败',
      });
    } finally {
      if (mountedRef.current && reqSeqRef.current === seq) {
        setCacheBusy(false);
      }
    }
  };

  return (
    <div className="flex flex-wrap items-center justify-between gap-3 border-t border-outline-variant/60 pt-3.5">
      <span className="text-xs text-on-surface-variant">
        本地题库缓存（data/questions_bank.db）
      </span>
      <div className="flex flex-wrap items-center gap-2">
        <Button
          type="button"
          variant="tonal"
          size="sm"
          onClick={handleExportCache}
          disabled={cacheBusy}
        >
          <Download className="h-3.5 w-3.5" aria-hidden="true" />
          导出题库缓存
        </Button>
        <Button
          type="button"
          variant="tonal"
          size="sm"
          onClick={handleImportCache}
          disabled={cacheBusy || taskRunning}
        >
          <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
          导入题库缓存
        </Button>
        {confirmClearCache ? (
          <>
            <Button
              type="button"
              variant="destructive"
              size="sm"
              onClick={handleClearCache}
              disabled={cacheBusy || taskRunning}
            >
              <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
              确认清理缓存
            </Button>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => setConfirmClearCache(false)}
              disabled={cacheBusy}
            >
              取消
            </Button>
          </>
        ) : (
          <Button
            type="button"
            variant="destructive-tonal"
            size="sm"
            onClick={() => {
              setCacheResult(null);
              setConfirmClearCache(true);
            }}
            disabled={cacheBusy || taskRunning}
          >
            <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
            清理题库缓存
          </Button>
        )}
      </div>
      {cacheResult && (
        <p
          role={cacheResult.type === 'error' ? 'alert' : 'status'}
          className={`w-full text-xs font-medium ${
            cacheResult.type === 'error'
              ? 'text-error'
              : cacheResult.type === 'info'
                ? 'text-on-surface-variant'
                : 'text-success'
          }`}
        >
          {cacheResult.message}
        </p>
      )}
    </div>
  );
}
