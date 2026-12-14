/**
 * 桌面端根组件：复用整套 Web 应用（登录 = 租户账号登录 / Agent 智能填报 / 报告生成），
 * 叠加桌面特有能力——服务器地址与大模型 API Key 设置面板。
 *
 * 仅 desktop 构建入口（src/main-desktop.tsx）挂载本组件；Web 入口不引入，零影响。
 */
import React, { useCallback, useState } from 'react';
import { BrowserRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { App as AntdApp, Button, ConfigProvider, Form, Input, Modal, Space, Tag, theme as antdTheme, message } from 'antd';
import zhCN from 'antd/locale/zh_CN';
import dayjs from 'dayjs';
import 'dayjs/locale/zh-cn';
import App from '@/App';
import {
  DEFAULT_SERVER_URL,
  getApiBaseUrl,
  getDesktopConfig,
  isDesktop,
  normalizeServerUrl,
  saveDesktopConfig,
} from '@/utils/desktopBridge';
import '@/styles/global.css';
import { ouiThemeToken } from '@/desktop/desktopTheme';

dayjs.locale('zh-cn');

const queryClient = new QueryClient({
  defaultOptions: {
    queries: { retry: 1, refetchOnWindowFocus: false, staleTime: 15_000 },
  },
});

/** 设置面板：服务器地址 + 大模型 API Key（本地 safeStorage 加密保存） */
function SettingsModal({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}): React.ReactElement {
  const [form] = Form.useForm<{ serverUrl: string; llmKey?: string }>();
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<{ ok: boolean; text: string } | null>(null);

  const initial = getDesktopConfig();

  const handleTest = useCallback(async () => {
    const values = form.getFieldsValue();
    const base = normalizeServerUrl(values.serverUrl || DEFAULT_SERVER_URL);
    setTesting(true);
    setTestResult(null);
    try {
      const headers: Record<string, string> = {};
      const key = (values.llmKey || '').trim();
      if (key) headers['X-LLM-API-KEY'] = key;
      const resp = await fetch(`${base}/health`, { headers });
      const body = (await resp.json()) as { code?: number; data?: { checks?: Record<string, string> } };
      if (resp.ok && body?.code === 0) {
        const db = body.data?.checks?.database ?? 'unknown';
        const llm = body.data?.checks?.llm ?? 'unknown';
        setTestResult({ ok: true, text: `连接成功（数据库 ${db} / 大模型 ${llm}）` });
      } else {
        setTestResult({ ok: false, text: `服务响应异常（HTTP ${resp.status}）` });
      }
    } catch (err) {
      setTestResult({ ok: false, text: `无法连接：${err instanceof Error ? err.message : String(err)}` });
    } finally {
      setTesting(false);
    }
  }, [form]);

  const handleSave = useCallback(async () => {
    const values = await form.validateFields();
    const serverUrl = normalizeServerUrl(values.serverUrl || DEFAULT_SERVER_URL);
    const llmKey = (values.llmKey || '').trim();
    await saveDesktopConfig({ serverUrl, llmKey });
    void message.success('设置已保存，立即生效');
    onClose();
  }, [form, onClose]);

  return (
    <Modal
      title="桌面端设置"
      open={open}
      onCancel={onClose}
      footer={[
        <Space key="actions">
          <Button onClick={onClose}>取消</Button>
          <Button loading={testing} onClick={() => void handleTest()}>
            测试连接
          </Button>
          <Button type="primary" onClick={() => void handleSave()}>
            保存
          </Button>
        </Space>,
      ]}
      destroyOnClose
    >
      <Form
        form={form}
        layout="vertical"
        initialValues={{ serverUrl: initial.serverUrl || DEFAULT_SERVER_URL, llmKey: initial.llmKey }}
        preserve={false}
      >
        <Form.Item
          name="serverUrl"
          label="服务器地址"
          rules={[{ required: true, message: '请填写服务器地址' }]}
          extra="后端服务地址，如 http://59.38.129.14:8080"
        >
          <Input placeholder="http://59.38.129.14:8080" allowClear />
        </Form.Item>
        <Form.Item
          name="llmKey"
          label="大模型 API Key（可选）"
          extra="填写自己的大模型 Key 后，智能填报与报告生成本机调用将使用该 Key 计费；留空则使用服务端统一配置。Key 仅保存在本机（系统级加密存储），按请求头传输、服务端不落盘不落日志。"
        >
          <Input.Password placeholder="留空使用服务端配置" autoComplete="new-password" />
        </Form.Item>
        {testResult && (
          <Form.Item>
            <Tag color={testResult.ok ? 'green' : 'red'}>{testResult.text}</Tag>
          </Form.Item>
        )}
      </Form>
    </Modal>
  );
}

/** 桌面根组件 */
export default function DesktopRoot(): React.ReactElement {
  const [settingsOpen, setSettingsOpen] = useState(!getApiBaseUrl());
  // 设置入口在侧栏左下角（AppLayout 桌面分支经事件唤起）；首启未配置服务器时自动弹出
  React.useEffect(() => {
    const onOpenSettings = () => setSettingsOpen(true);
    window.addEventListener('ohs-open-settings', onOpenSettings);
    return () => window.removeEventListener('ohs-open-settings', onOpenSettings);
  }, []);
  // 非桌面环境兜底（正常不会发生：仅桌面入口挂载）
  if (!isDesktop()) {
    return <App />;
  }
  return (
    <ConfigProvider
      locale={zhCN}
      theme={{ algorithm: antdTheme.defaultAlgorithm, token: ouiThemeToken }}
    >
      <AntdApp>
        <QueryClientProvider client={queryClient}>
          <BrowserRouter>
            <App />
          </BrowserRouter>
        </QueryClientProvider>
        <SettingsModal open={settingsOpen} onClose={() => setSettingsOpen(false)} />
      </AntdApp>
    </ConfigProvider>
  );
}
