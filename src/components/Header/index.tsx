
import styles from './index.module.less';

interface HeaderProps {
  children?: React.ReactNode;
  hide?: boolean;
}

function Header(props: HeaderProps) {
  const { children, hide } = props;

  return (
    <div
      className={styles.header}
      style={{
        display: hide ? 'none' : 'flex',
      }}
    >
      <div className={styles['header-logo']}>
        <span className={styles['header-logo-text']}>李小白体验</span>
      </div>
      {children}
    </div>
  );
}

export default Header;
