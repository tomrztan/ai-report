import { Button, Result } from 'antd';
import { useNavigate } from 'react-router-dom';

export default function NotFoundPage() {
  const navigate = useNavigate();
  return (
    <Result
      status="404"
      title="页面不存在"
      subTitle="请确认访问地址是否正确"
      extra={
        <Button type="primary" onClick={() => navigate('/agent/chat')}>
          返回智能填报
        </Button>
      }
    />
  );
}
