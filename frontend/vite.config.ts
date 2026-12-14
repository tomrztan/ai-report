import { defineConfig, type UserConfig } from 'vite';
import react from '@vitejs/plugin-react';
import { fileURLToPath, URL } from 'node:url';

/**
 * Vite 配置
 * - 开发期通过 proxy 将 /api 与 /health 转发到后端 FastAPI（默认 http://127.0.0.1:8000）
 * - 路径别名 @ -> src
 * - `--mode desktop`：桌面端构建（Electron 渲染层）——入口 index-desktop.html、
 *   相对路径 base './'（app:// 协议加载）、产物 dist-desktop；Web 部署构建不受影响
 */
const backendTarget = process.env.VITE_PROXY_TARGET ?? 'http://127.0.0.1:8000';

export default defineConfig(({ mode }: { mode: string }): UserConfig => {
  const desktop = mode === 'desktop';
  return {
    plugins: [react()],
    base: desktop ? './' : undefined,
    resolve: {
      alias: {
        '@': fileURLToPath(new URL('./src', import.meta.url)),
      },
    },
    server: {
      host: true,
      port: 5173,
      open: false,
      proxy: {
        '/api': {
          target: backendTarget,
          changeOrigin: true,
        },
        '/health': {
          target: backendTarget,
          changeOrigin: true,
        },
      },
    },
    build: {
      outDir: desktop ? 'dist-desktop' : 'dist',
      sourcemap: false,
      chunkSizeWarningLimit: 1500,
      rollupOptions: {
        input: desktop
          ? { index: fileURLToPath(new URL('./index-desktop.html', import.meta.url)) }
          : undefined,
        output: {
          manualChunks: {
            react: ['react', 'react-dom', 'react-router-dom'],
            antd: ['antd', '@ant-design/icons'],
            markdown: ['react-markdown', 'remark-gfm'],
          },
        },
      },
    },
  };
});
