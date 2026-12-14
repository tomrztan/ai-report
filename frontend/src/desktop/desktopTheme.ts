/**
 * 桌面端（Electron）AntD 主题令牌：Samsung One UI 触感。
 *
 * 与 src/styles/tokens.css 的 --oui-* CSS 变量保持同源取值（AntD token 不支持 var()，
 * 需以字面量同步，改动时两处必须一起更新）。与 Web 端 iX 主题（main.tsx ixThemeToken）
 * 的关系：同一品牌青血缘（#009999 家族），触感更柔和——控件圆角 8 / 容器圆角 16、
 * 36px 控件高度、14px 基准字号；仅桌面入口（DesktopRoot ConfigProvider）消费，
 * Web 端 iX 主题不受影响。
 * 状态色取 --oui-* muted 语义色（白底文字对比度均 ≥4.5:1）。
 */
export const ouiThemeToken = {
  colorPrimary: '#008080',
  colorSuccess: '#237a57',
  colorWarning: '#a86500',
  colorError: '#c94f4f',
  colorInfo: '#00646b',
  colorLink: '#008080',
  colorBgLayout: '#f4f6f8',
  colorBorder: '#e2e6ea',
  colorBorderSecondary: '#eceff2',
  colorText: '#1b1f24',
  colorTextSecondary: '#4d5560',
  colorTextTertiary: '#8a929c',
  borderRadius: 8,
  borderRadiusLG: 16,
  fontSize: 14,
  controlHeight: 36,
} as const;
