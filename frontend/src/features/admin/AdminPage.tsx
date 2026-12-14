import {
  Building2,
  CheckCircle2,
  Lock,
  Search,
  ShieldCheck,
  Users,
} from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  DEMO_ADMIN_USERS,
  DEMO_AUDIT_LOG,
  DEMO_SESSIONS,
  type DemoAdminUser,
} from '@/adapters/demo/workspaceFixtures';
import { useDemoContext } from '@/app/providers/DemoContextProvider';
import { useLocale } from '@/app/providers/I18nProvider';
import { BidiValue } from '@/components/ui/BidiValue';
import { Button } from '@/components/ui/Button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/Card';
import { ContractCapabilityBadge } from '@/components/ui/ContractCapabilityBadge';
import { MediaPosterSlot } from '@/components/ui/MediaPosterSlot';
import { StatusBadge } from '@/components/ui/StatusBadge';
import {
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableHeaderCell,
  TableRow,
} from '@/components/ui/Table';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/Tabs';

export function AdminPage() {
  const { t } = useTranslation();
  const { locale } = useLocale();
  const { activeOrganization, activeFactory, factories } = useDemoContext();

  const isAr = locale === 'ar';
  const [activeTab, setActiveTab] = useState('users');
  const [query, setQuery] = useState('');
  const [selectedUserId, setSelectedUserId] = useState<string>(DEMO_ADMIN_USERS[0]!.id);

  const selectedUser: DemoAdminUser =
    DEMO_ADMIN_USERS.find((u) => u.id === selectedUserId) ?? DEMO_ADMIN_USERS[0]!;

  const filteredUsers = DEMO_ADMIN_USERS.filter((u) => {
    const q = query.trim().toLowerCase();
    return (
      !q ||
      u.name.toLowerCase().includes(q) ||
      u.email.toLowerCase().includes(q) ||
      u.role.toLowerCase().includes(q)
    );
  });

  return (
    <div className="space-y-5 tm-enter">
      {/* Header matching 14-admin-settings.png */}
      <MediaPosterSlot kind={activeFactory.sector} alt={t('nav.admin')}>
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <StatusBadge tone="brand" label={t('common.demoData')} />
              <ContractCapabilityBadge classification="preview_only" />
            </div>
            <h1 className="text-2xl sm:text-3xl font-bold tracking-[-0.02em]" style={{ color: 'var(--text-primary)' }}>
              {isAr ? 'الإدارة والمستخدمون والصلاحيات' : 'Administration & Access'}
            </h1>
            <p className="text-xs sm:text-sm" style={{ color: 'var(--text-secondary)' }}>
              {isAr
                ? 'استعراض عضوية المؤسسة والأدوار ومنح صلاحيات المصانع والجلسات (تعديل الصلاحيات الإنتاجي بانتظار تكامل الخادم).'
                : 'Inspect organization membership, roles, factory access grants, and active sessions. Production mutations remain gated.'}
            </p>
          </div>
          <Button variant="primary" size="sm" disabled title="Admin mutations availability pending">
            <Lock className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{isAr ? '+ إضافة مستخدم (غير متاح)' : '+ Add User (Pending)'}</span>
          </Button>
        </div>
      </MediaPosterSlot>

      <Tabs value={activeTab} onValueChange={setActiveTab}>
        <TabsList ariaLabel={isAr ? 'أقسام الإدارة' : 'Administration sections'}>
          <TabsTrigger value="users">{isAr ? 'المستخدمون والصلاحيات' : 'Users & Access'}</TabsTrigger>
          <TabsTrigger value="organization">{isAr ? 'المؤسسة والمصانع' : 'Organization'}</TabsTrigger>
          <TabsTrigger value="security">{isAr ? 'الأمان والجلسات' : 'Security & Sessions'}</TabsTrigger>
          <TabsTrigger value="audit">{isAr ? 'سجل التدقيق' : 'Audit Log'}</TabsTrigger>
        </TabsList>

        <TabsContent value="users" className="space-y-5">
          <div className="grid grid-cols-1 gap-5 xl:grid-cols-12">
            {/* Users Table */}
            <Card className="xl:col-span-7">
              <CardHeader>
                <div className="flex items-center gap-2">
                  <Users className="h-4 w-4" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />
                  <div>
                    <CardTitle>{isAr ? 'المستخدمون (بيانات تجريبية)' : 'Users (Demo Data)'}</CardTitle>
                    <CardDescription>{isAr ? 'اختر مستخدمًا لعرض الدور ونطاق المصانع.' : 'Click a row to inspect role permissions and factory grants.'}</CardDescription>
                  </div>
                </div>
                <div className="relative w-56">
                  <Search className="pointer-events-none absolute top-1/2 start-3 h-3.5 w-3.5 -translate-y-1/2" style={{ color: 'var(--text-secondary)' }} aria-hidden="true" />
                  <input
                    type="search"
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                    placeholder={isAr ? 'ابحث بالاسم أو البريد...' : 'Search name or email...'}
                    aria-label="Search users"
                    className="h-9 w-full rounded-[var(--radius-btn)] border ps-9 pe-3 text-xs"
                    style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)', color: 'var(--text-primary)' }}
                  />
                </div>
              </CardHeader>
              <CardContent>
                <TableContainer ariaLabel="Organization users table">
                  <Table>
                    <TableHead>
                      <tr>
                        <TableHeaderCell>{isAr ? 'الاسم' : 'Name'}</TableHeaderCell>
                        <TableHeaderCell>{isAr ? 'البريد الإلكتروني' : 'Email'}</TableHeaderCell>
                        <TableHeaderCell>{isAr ? 'الدور' : 'Role'}</TableHeaderCell>
                        <TableHeaderCell>{isAr ? 'النطاق' : 'Access Scope'}</TableHeaderCell>
                        <TableHeaderCell>{isAr ? 'الحالة' : 'Status'}</TableHeaderCell>
                      </tr>
                    </TableHead>
                    <TableBody>
                      {filteredUsers.map((u) => (
                        <TableRow
                          key={u.id}
                          style={u.id === selectedUser.id ? { backgroundColor: 'var(--brand-tint)' } : undefined}
                        >
                          <TableCell>
                            <button
                              type="button"
                              onClick={() => setSelectedUserId(u.id)}
                              className="flex items-center gap-2 font-semibold cursor-pointer hover:underline"
                            >
                              <span
                                className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-[10px] font-bold"
                                style={{ backgroundColor: 'var(--surface-elevated)', color: 'var(--brand-text)' }}
                              >
                                {u.initials}
                              </span>
                              <span>{u.name}</span>
                            </button>
                          </TableCell>
                          <TableCell><BidiValue mono className="text-[11px]">{u.email}</BidiValue></TableCell>
                          <TableCell>
                            <StatusBadge tone={u.role === 'Administrator' ? 'brand' : 'neutral'} label={u.role} />
                          </TableCell>
                          <TableCell className="text-xs">{u.scope}</TableCell>
                          <TableCell>
                            <StatusBadge tone={u.status === 'Active' ? 'success' : 'neutral'} label={u.status} />
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </TableContainer>
              </CardContent>
            </Card>

            {/* Right Role & Factory Grants Panel */}
            <Card className="xl:col-span-5">
              <CardHeader>
                <div>
                  <CardTitle>{isAr ? 'تفاصيل الدور ومنح المصانع' : 'Role & Access Details'}</CardTitle>
                  <CardDescription>{selectedUser.name} · <BidiValue mono>{selectedUser.email}</BidiValue></CardDescription>
                </div>
                <StatusBadge tone="brand" label={selectedUser.role} />
              </CardHeader>
              <CardContent className="space-y-4 text-xs">
                <div className="space-y-2">
                  <div className="font-semibold" style={{ color: 'var(--text-primary)' }}>
                    {isAr ? 'الصلاحيات التوضيحية (معاينة)' : 'Illustrative Permissions (Preview)'}
                  </div>
                  <ul className="space-y-1.5">
                    {selectedUser.permissions.map((perm) => (
                      <li key={perm} className="flex items-center gap-2" style={{ color: 'var(--text-secondary)' }}>
                        <CheckCircle2 className="h-3.5 w-3.5 shrink-0" style={{ color: 'var(--status-success)' }} aria-hidden="true" />
                        <span>{perm}</span>
                      </li>
                    ))}
                  </ul>
                </div>

                <div className="space-y-2 border-t pt-3" style={{ borderColor: 'var(--border)' }}>
                  <div className="font-semibold" style={{ color: 'var(--text-primary)' }}>
                    {isAr ? 'منح الوصول للمصانع (RLS)' : 'Factory Access Grants (RLS Scope)'}
                  </div>
                  <div className="space-y-1.5">
                    {factories.map((f) => {
                      const granted = selectedUser.factories.includes(f.nameEn);
                      return (
                        <div
                          key={f.factoryId}
                          className="flex items-center justify-between rounded-[var(--radius-sm)] border px-2.5 py-2"
                          style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)' }}
                        >
                          <span>{isAr ? f.nameAr : f.nameEn}</span>
                          <StatusBadge tone={granted ? 'success' : 'neutral'} label={granted ? 'Granted (Demo)' : 'No Access'} />
                        </div>
                      );
                    })}
                  </div>
                </div>

                <div className="rounded-[var(--radius-btn)] border p-3 text-[11px]" style={{ backgroundColor: 'var(--brand-tint)', borderColor: 'var(--brand-border)', color: 'var(--brand-text)' }}>
                  {isAr
                    ? 'تعديل المستخدمين أو الصلاحيات الإنتاجية غير متاح — صلاحيات الخادم وRLS هي المرجع الوحيد.'
                    : 'Administrative mutations are unavailable in demo mode — Backend server-side RLS grants are authoritative.'}
                </div>
              </CardContent>
            </Card>
          </div>
        </TabsContent>

        <TabsContent value="organization">
          <Card>
            <CardHeader>
              <div className="flex items-center gap-2">
                <Building2 className="h-4 w-4" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />
                <CardTitle>{isAr ? activeOrganization.nameAr : activeOrganization.nameEn}</CardTitle>
              </div>
            </CardHeader>
            <CardContent className="space-y-2 text-xs" style={{ color: 'var(--text-secondary)' }}>
              <div><strong>Organization ID (Demo):</strong> <BidiValue mono>{activeOrganization.organizationId}</BidiValue></div>
              <div><strong>Scoped Factories:</strong> <BidiValue>{factories.length}</BidiValue></div>
              <div><strong>Tenant Isolation:</strong> PostgreSQL Row-Level Security (RLS) enforced server-side</div>
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="security">
          <Card>
            <CardHeader>
              <div className="flex items-center gap-2">
                <ShieldCheck className="h-4 w-4" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />
                <CardTitle>{isAr ? 'الأمان وإدارة الجلسات (تجريبي)' : 'Security & Sessions (Demo Data)'}</CardTitle>
              </div>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3 text-xs">
                <div className="rounded-[var(--radius-btn)] border p-3" style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)' }}>
                  <div style={{ color: 'var(--text-secondary)' }}>MFA Policy</div>
                  <div className="mt-1 font-semibold">Fail-Closed on Production Backend</div>
                </div>
                <div className="rounded-[var(--radius-btn)] border p-3" style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)' }}>
                  <div style={{ color: 'var(--text-secondary)' }}>Current Mode</div>
                  <div className="mt-1 font-semibold">Isolated Demo Preview</div>
                </div>
                <div className="rounded-[var(--radius-btn)] border p-3" style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)' }}>
                  <div style={{ color: 'var(--text-secondary)' }}>Session Operations</div>
                  <div className="mt-1 font-semibold"><BidiValue mono>getSession / logout</BidiValue> (Provisional)</div>
                </div>
              </div>

              <TableContainer ariaLabel="Recent sessions table">
                <Table>
                  <TableHead>
                    <tr>
                      <TableHeaderCell>Device / Browser</TableHeaderCell>
                      <TableHeaderCell>Location</TableHeaderCell>
                      <TableHeaderCell>Signed In</TableHeaderCell>
                      <TableHeaderCell>State</TableHeaderCell>
                    </tr>
                  </TableHead>
                  <TableBody>
                    {DEMO_SESSIONS.map((s) => (
                      <TableRow key={s.id}>
                        <TableCell className="font-medium">{s.device}</TableCell>
                        <TableCell>{s.location}</TableCell>
                        <TableCell><BidiValue mono>{s.signedIn}</BidiValue></TableCell>
                        <TableCell>
                          <StatusBadge tone={s.current ? 'success' : 'neutral'} label={s.current ? 'Current Preview' : 'Historical'} />
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </TableContainer>
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="audit">
          <Card>
            <CardHeader>
              <CardTitle>{isAr ? 'سجل التدقيق الأمني (تجريبي)' : 'Governance Audit Log (Demo)'}</CardTitle>
            </CardHeader>
            <CardContent>
              <TableContainer ariaLabel="Audit log table">
                <Table>
                  <TableHead>
                    <tr>
                      <TableHeaderCell>Time</TableHeaderCell>
                      <TableHeaderCell>Actor</TableHeaderCell>
                      <TableHeaderCell>Event</TableHeaderCell>
                      <TableHeaderCell>Outcome</TableHeaderCell>
                    </tr>
                  </TableHead>
                  <TableBody>
                    {DEMO_AUDIT_LOG.map((a) => (
                      <TableRow key={a.id}>
                        <TableCell className="whitespace-nowrap"><BidiValue mono>{a.time}</BidiValue></TableCell>
                        <TableCell><BidiValue mono>{a.actor}</BidiValue></TableCell>
                        <TableCell>{a.action}</TableCell>
                        <TableCell>
                          <StatusBadge tone={a.outcome.includes('Blocked') ? 'error' : 'info'} label={a.outcome} />
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </TableContainer>
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>
    </div>
  );
}
