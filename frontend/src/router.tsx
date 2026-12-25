import {
  createRootRoute,
  createRoute,
  createRouter,
  type RouterHistory,
} from '@tanstack/react-router';
import { SplitPersonPage } from '@/routes/finance/splits/person';
import { SplitsPage } from '@/routes/finance/splits/splits';
import { AppShell } from './components/app-shell';
import { errorMessage } from './lib/errors';
import { viewTransitionTypes } from './lib/transitions';
import { EnrolPage } from './routes/auth/enrol';
import { LoginPage, validateLoginSearch } from './routes/auth/login';
import { AccountsPage } from './routes/finance/accounts';
import { BudgetsPage, validateBudgetSearch } from './routes/finance/budgets';
import { CallbackPage, validateCallbackSearch } from './routes/finance/callback';
import { CategoriesPage } from './routes/finance/categories';
import { ConnectionsPage } from './routes/finance/connections';
import { InvestmentsPage } from './routes/finance/investments';
import { MerchantsPage } from './routes/finance/merchants';
import { MorePage } from './routes/finance/more';
import { RecurringPage } from './routes/finance/recurring';
import { RulesPage } from './routes/finance/rules';
import { CategorySpendingPage, MerchantSpendingPage } from './routes/finance/spending/detail';
import { validateSpendingSearch } from './routes/finance/spending/search';
import { SpendingPage } from './routes/finance/spending/spending';
import { TransactionsPage, validateTransactionSearch } from './routes/finance/transactions';
import { ActivitiesPage } from './routes/health/activities/activities';
import { ActivityPage } from './routes/health/activities/activity';
import { validateActivitiesSearch } from './routes/health/activities/search';
import { BodyPage } from './routes/health/body/body';
import { validateBodySearch } from './routes/health/body/search';
import { GarminPage } from './routes/health/garmin/garmin';
import { HealthMorePage } from './routes/health/more/more';
import { PerformancePage } from './routes/health/performance/performance';
import { validatePerformanceSearch } from './routes/health/performance/search';
import { RecoveryPage } from './routes/health/recovery/recovery';
import { validateRecoverySearch } from './routes/health/recovery/search';
import { validateSleepSearch } from './routes/health/sleep/search';
import { SleepPage } from './routes/health/sleep/sleep';
import { TodayPage } from './routes/health/today/today';
import { validateTrainingSearch } from './routes/health/training/search';
import { TrainingPage } from './routes/health/training/training';
import { HomePage } from './routes/home';
import { NotificationsPage } from './routes/settings/notifications';
import { PeoplePage } from './routes/settings/people';
import { SecurityPage } from './routes/settings/security';
import { BanksGuide } from './routes/setup/banks';
import { GarminGuide } from './routes/setup/garmin';
import { SetupPage } from './routes/setup/setup';
import { Trading212Guide } from './routes/setup/trading212';

const rootRoute = createRootRoute({
  component: AppShell,
  errorComponent: ({ error }) => (
    <div className="p-8">
      <h1 className="text-2xl font-semibold">Something broke</h1>
      <p className="mt-2 text-sm text-muted-foreground">{errorMessage(error)}</p>
    </div>
  ),
});

const routeTree = rootRoute.addChildren([
  createRoute({ getParentRoute: () => rootRoute, path: '/', component: HomePage }),
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/finance/accounts',
    component: AccountsPage,
  }),
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/finance/investments',
    component: InvestmentsPage,
  }),
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/finance/spending',
    validateSearch: validateSpendingSearch,
    component: SpendingPage,
  }),
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/finance/spending/category/$id',
    validateSearch: validateSpendingSearch,
    component: CategorySpendingPage,
  }),
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/finance/spending/merchant/$id',
    validateSearch: validateSpendingSearch,
    component: MerchantSpendingPage,
  }),
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/finance/transactions',
    validateSearch: validateTransactionSearch,
    component: TransactionsPage,
  }),
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/finance/categories',
    component: CategoriesPage,
  }),
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/finance/budgets',
    validateSearch: validateBudgetSearch,
    component: BudgetsPage,
  }),
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/finance/splits',
    component: SplitsPage,
  }),
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/finance/splits/$id',
    component: SplitPersonPage,
  }),
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/finance/recurring',
    component: RecurringPage,
  }),
  createRoute({ getParentRoute: () => rootRoute, path: '/finance/rules', component: RulesPage }),
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/finance/merchants',
    component: MerchantsPage,
  }),
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/finance/connections',
    component: ConnectionsPage,
  }),
  createRoute({ getParentRoute: () => rootRoute, path: '/finance/more', component: MorePage }),
  createRoute({ getParentRoute: () => rootRoute, path: '/health', component: TodayPage }),
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/health/activities',
    validateSearch: validateActivitiesSearch,
    component: ActivitiesPage,
  }),
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/health/activities/$id',
    component: ActivityPage,
  }),
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/health/training',
    component: TrainingPage,
    validateSearch: validateTrainingSearch,
  }),
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/health/performance',
    component: PerformancePage,
    validateSearch: validatePerformanceSearch,
  }),
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/health/recovery',
    component: RecoveryPage,
    validateSearch: validateRecoverySearch,
  }),
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/health/sleep',
    validateSearch: validateSleepSearch,
    component: SleepPage,
  }),
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/health/body',
    component: BodyPage,
    validateSearch: validateBodySearch,
  }),
  createRoute({ getParentRoute: () => rootRoute, path: '/health/garmin', component: GarminPage }),
  createRoute({ getParentRoute: () => rootRoute, path: '/health/more', component: HealthMorePage }),
  // Hub-wide: push alerts on the phone (M9 P6), from either domain's More page.
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/settings/notifications',
    component: NotificationsPage,
  }),
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/settings/security',
    component: SecurityPage,
  }),
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/settings/people',
    component: PeoplePage,
  }),
  // Linking banks, Trading 212 and Garmin, step by step (M10 U6).
  createRoute({ getParentRoute: () => rootRoute, path: '/setup', component: SetupPage }),
  createRoute({ getParentRoute: () => rootRoute, path: '/setup/banks', component: BanksGuide }),
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/setup/trading212',
    component: Trading212Guide,
  }),
  createRoute({ getParentRoute: () => rootRoute, path: '/setup/garmin', component: GarminGuide }),
  // Passkey login (M5): these two stand outside the app's shell.
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/login',
    validateSearch: validateLoginSearch,
    component: LoginPage,
  }),
  createRoute({ getParentRoute: () => rootRoute, path: '/enrol', component: EnrolPage }),
  // Where the bank sends the browser back after authorization (Enable Banking redirect URL).
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/finance/connections/callback',
    validateSearch: validateCallbackSearch,
    component: CallbackPage,
  }),
]);

export function createAppRouter(history?: RouterHistory) {
  return createRouter({
    routeTree,
    history,
    // Back to a list returns to where it was (M9 P5).
    scrollRestoration: true,
    // Detail pages slide in and out; everything else is instant (lib/transitions.ts).
    defaultViewTransition: { types: viewTransitionTypes },
  });
}

export const router = createAppRouter();

declare module '@tanstack/react-router' {
  interface Register {
    router: typeof router;
  }
}
