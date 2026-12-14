/**
 * 路由与全局布局（P0 全部 11 页 + P1 合规检查 / 机构资质 / 模型优化 + 阶段 2 语义坐标系 /
 * 上下文记忆 + MT-B3 登录页与租户管理）。
 *
 * MT-B3 动态路由：按 GET /api/me/menu 菜单功能包条件注册路由——
 * 未启用的菜单不渲染导航也不注册路由（直连 URL 落 404 页）；me/menu 失败回退全量
 * （见 useMeMenu）；/admin/tenants 仅平台身份注册。
 */
import { Suspense, lazy } from 'react';
import { Navigate, Route, Routes } from 'react-router-dom';
import { Spin } from 'antd';
import AppLayout, { RootRedirect } from '@/components/Layout/AppLayout';
import LoginPage from '@/views/LoginPage';
import NotFoundPage from '@/views/NotFoundPage';
import { useMeMenu } from '@/hooks/useMeMenu';
import { useAuthStore } from '@/stores/authStore';

// 路由级代码分割，减小首屏体积
const TaskListPage = lazy(() => import('@/views/TaskListPage'));
const TaskDetailPage = lazy(() => import('@/views/TaskDetailPage'));
const MaterialsPage = lazy(() => import('@/views/MaterialsPage'));
const AgentChatPage = lazy(() => import('@/views/AgentChatPage'));
const TemplatesPage = lazy(() => import('@/views/TemplatesPage'));
const ReportsPage = lazy(() => import('@/views/ReportsPage'));
const AuditsPage = lazy(() => import('@/views/AuditsPage'));
const PromptsPage = lazy(() => import('@/views/PromptsPage'));
const StandardsPage = lazy(() => import('@/views/StandardsPage'));
const AnnotationsPage = lazy(() => import('@/views/AnnotationsPage'));
const LogsPage = lazy(() => import('@/views/LogsPage'));
const CompliancePage = lazy(() => import('@/views/CompliancePage'));
const AgenciesPage = lazy(() => import('@/views/AgenciesPage'));
const OptimizationPage = lazy(() => import('@/views/OptimizationPage'));
const SemanticCoordinatePage = lazy(() => import('@/views/SemanticCoordinatePage'));
const MemoryPage = lazy(() => import('@/views/MemoryPage'));
const TenantsPage = lazy(() => import('@/views/admin/TenantsPage'));
const TenantSelfUsersPage = lazy(() => import('@/views/admin/TenantSelfUsersPage'));

function PageFallback() {
  return (
    <div style={{ display: 'flex', justifyContent: 'center', padding: '80px 0' }}>
      <Spin tip="页面加载中..." size="large" />
    </div>
  );
}

export default function App() {
  // menuKeys = null（me/menu 失败或未返回）时全量放行，向后兼容 auth-off 开发态
  const { menuKeys, isPlatform } = useMeMenu();
  // MT-05：用户管理为治理面路由，不受功能包门控，按角色注册（tenant_admin / 平台身份）
  const role = useAuthStore((state) => state.role);
  const isTenantAdmin = role === 'tenant_admin';
  const enabled = (key: string): boolean => menuKeys === null || menuKeys.has(key);

  return (
    <Suspense fallback={<PageFallback />}>
      <Routes>
        {/* 登录页独立于应用布局（MT-B3）；已登录访问自动重定向回系统 */}
        <Route path="/login" element={<LoginPage />} />
        <Route element={<AppLayout />}>
          <Route index element={<RootRedirect />} />
          {enabled('/tasks') ? (
            <>
              <Route path="/tasks" element={<TaskListPage />} />
              <Route path="/tasks/:taskId" element={<TaskDetailPage />} />
            </>
          ) : null}
          {enabled('/materials') ? <Route path="/materials" element={<MaterialsPage />} /> : null}
          {enabled('/agent/chat') ? <Route path="/agent/chat" element={<AgentChatPage />} /> : null}
          {enabled('/templates') ? <Route path="/templates" element={<TemplatesPage />} /> : null}
          {enabled('/reports') ? <Route path="/reports" element={<ReportsPage />} /> : null}
          {enabled('/audits') ? <Route path="/audits" element={<AuditsPage />} /> : null}
          {enabled('/prompts') ? <Route path="/prompts" element={<PromptsPage />} /> : null}
          {enabled('/standards') ? <Route path="/standards" element={<StandardsPage />} /> : null}
          {enabled('/annotations') ? (
            <Route path="/annotations" element={<AnnotationsPage />} />
          ) : null}
          {enabled('/compliance') ? <Route path="/compliance" element={<CompliancePage />} /> : null}
          {enabled('/agencies') ? <Route path="/agencies" element={<AgenciesPage />} /> : null}
          {enabled('/optimization') ? (
            <Route path="/optimization" element={<OptimizationPage />} />
          ) : null}
          {enabled('/semantic') ? <Route path="/semantic" element={<SemanticCoordinatePage />} /> : null}
          {enabled('/memory') ? <Route path="/memory" element={<MemoryPage />} /> : null}
          {enabled('/logs') ? <Route path="/logs" element={<LogsPage />} /> : null}
          {/* 平台保留路由：仅超级管理员注册（租户身份直连 URL 落 404，后端另有 403 兜底） */}
          {isPlatform ? <Route path="/admin/tenants" element={<TenantsPage />} /> : null}
          {/* 治理面路由（MT-05）：不受功能包门控，仅租户管理员 / 平台身份注册 */}
          {isPlatform || isTenantAdmin ? (
            <Route path="/tenant/users" element={<TenantSelfUsersPage />} />
          ) : null}
          <Route path="/404" element={<NotFoundPage />} />
          <Route path="*" element={<Navigate to="/404" replace />} />
        </Route>
      </Routes>
    </Suspense>
  );
}
