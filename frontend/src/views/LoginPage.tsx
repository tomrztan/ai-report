/**
 * 登录页（MT-B3 / MT-05）：username / password（+ 可选 tenant_code 多机构同名消歧）。
 * 调 POST /api/auth/login；后端 message 直显（统一 401 文案、429 限流锁定提示）。
 * 已登录访问 /login 自动重定向 /tasks；登录成功进入 /tasks。
 * 轻量路由守卫约定：不强制阻断（auth-off 开发态可经「接口凭证」免登录使用），
 * 仅在收到 401 时由 http 拦截器统一引导至此页。
 */
import { useState } from 'react';
import { Alert, Button, Card, Form, Input, Typography } from 'antd';
import { ApartmentOutlined, LockOutlined, SafetyCertificateOutlined, UserOutlined } from '@ant-design/icons';
import { Navigate, useNavigate } from 'react-router-dom';
import { loginApi } from '@/api/auth';
import { resolveErrorMessage } from '@/api/http';
import { useAuthStore } from '@/stores/authStore';
import type { LoginPayload } from '@/types/auth';
import styles from './LoginPage.module.css';

const { Text, Title } = Typography;

export default function LoginPage() {
  const token = useAuthStore((state) => state.token);
  const loginSuccess = useAuthStore((state) => state.loginSuccess);
  const navigate = useNavigate();
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  // 已登录访问登录页：直接回系统（避免二次登录覆盖活跃会话）
  if (token) {
    return <Navigate to="/tasks" replace />;
  }

  const handleFinish = async (values: LoginPayload) => {
    setSubmitting(true);
    setError(null);
    try {
      const data = await loginApi({
        username: values.username.trim(),
        password: values.password,
        tenant_code: values.tenant_code?.trim() || undefined,
      });
      loginSuccess(data);
      navigate('/tasks', { replace: true });
    } catch (err) {
      // 后端 message 直显（用户名或密码错误 / 账号已停用 / 租户已停用 / 限流锁定）
      setError(resolveErrorMessage(err));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className={styles.wrap}>
      <Card className={styles.card}>
        <div className={styles.brand}>
          <SafetyCertificateOutlined className={styles.brandIcon} />
          <Title level={4} className={styles.brandTitle}>
            职业卫生智能管理系统
          </Title>
          <Text type="secondary">多租户账号登录</Text>
        </div>
        {error ? (
          <Alert className={styles.error} type="error" showIcon message={error} />
        ) : null}
        <Form<LoginPayload> layout="vertical" onFinish={handleFinish} requiredMark={false}>
          <Form.Item
            name="username"
            label="用户名"
            rules={[{ required: true, message: '请输入用户名' }]}
          >
            <Input prefix={<UserOutlined />} placeholder="用户名" autoComplete="username" />
          </Form.Item>
          <Form.Item
            name="password"
            label="密码"
            rules={[{ required: true, message: '请输入密码' }]}
          >
            <Input.Password prefix={<LockOutlined />} placeholder="密码" autoComplete="current-password" />
          </Form.Item>
          <Form.Item
            name="tenant_code"
            label="租户编码（选填）"
            extra="账号归属多个机构时填写，用于消歧"
          >
            <Input prefix={<ApartmentOutlined />} placeholder="如 gbz-demo" autoComplete="off" />
          </Form.Item>
          <Button type="primary" htmlType="submit" block loading={submitting}>
            登录
          </Button>
        </Form>
        <Text type="secondary" className={styles.hint}>
          开发态（auth-off）可不登录，经侧边栏「接口凭证」配置 API Key 使用
        </Text>
      </Card>
    </div>
  );
}
