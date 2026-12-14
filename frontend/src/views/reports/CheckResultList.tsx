/** 合规检查结果明细（Q1 返回的 items：check_id / 结论 / 逐条问题） */
import { Alert, Space, Tag, Typography } from 'antd';
import type { ComplianceCheckExecuteResult } from '@/types/compliance';

const { Text } = Typography;

export interface CheckResultListProps {
  result: ComplianceCheckExecuteResult;
}

/** 生成稳定的 issue key（content / archive 两类 issue 字段不同） */
function issueKey(checkId: string, issue: { item_code?: string; field?: string }, index: number): string {
  return `${checkId}_${issue.item_code ?? issue.field ?? 'issue'}_${index}`;
}

export default function CheckResultList({ result }: CheckResultListProps) {
  return (
    <div>
      <Text strong>合规检查明细（结果已留存，可在「合规检查」页查询）</Text>
      {result.items.map((check) => (
        <div key={check.check_id} style={{ marginTop: 8 }}>
          <Space size={6} wrap>
            <Tag bordered={false} color={check.passed ? 'green' : 'red'}>
              {check.check_type === 'content' ? 'GC-01 内容' : check.check_type === 'signature' ? 'GC-02 签名盖章' : 'GC-03 归档'}
            </Tag>
            {check.rule_no ? <Tag bordered={false}>规则 {check.rule_no}</Tag> : null}
            <Text type={check.passed ? 'secondary' : 'danger'}>
              {check.passed ? '通过' : `${check.issues.length} 个问题`}
            </Text>
            <Text type="secondary" style={{ fontSize: 12 }}>check_id {check.check_id}</Text>
          </Space>
          {check.issues.map((issue, index) => (
            <Alert
              key={issueKey(check.check_id, issue, index)}
              type={issue.severity === 'error' ? 'error' : 'warning'}
              showIcon
              style={{ marginTop: 6 }}
              message={`${issue.field ?? issue.item_code ?? '检查项'}：${issue.message}`}
            />
          ))}
        </div>
      ))}
    </div>
  );
}
