import {
  Component,
  OnInit,
  OnDestroy,
  ElementRef,
  HostListener,
  ViewChild,
  inject,
} from '@angular/core';
import { HttpErrorResponse } from '@angular/common/http';

import {
  ApiService,
} from '../../core/services/api.service';

import {
  EcoPermissionService,
} from '../../core/services/eco-permission.service';

import {
  monthLabel,
} from '../../shared/utils/month-label';

import { DOCUMENT } from '@angular/common';
import { Subject, Subscription, interval, takeUntil, finalize } from 'rxjs';

import { Eco } from './eco.model';

import {
  COLUMN_GROUPS,
  EcoColumn,
  EcoColumnGroup,
  FIELD_TYPES,
  YES_NO_OPTIONS,
  isCalculatedField,
} from './eco-fields';


interface EcoReplacementPreview {
  current_rows: number;
  new_rows: number;
  error_rows: number;
  duplicate_rows: number;
  warning_rows: number;
  can_replace: boolean;
  preview_token: string | null;
  issue_pages: number;
  issues: { excel_row: number; errors: string[]; warnings: string[] }[];
}

interface EcoReplacementResult {
  previous_rows: number;
  inserted_rows: number;
  removed_rows?: number;
  current_rows?: number;
  warning_rows?: number;
}

type ReplacementIssueKind = 'Erro' | 'Duplicidade' | 'Aviso';

interface ReplacementDiagnostic {
  excelRow: number;
  kind: ReplacementIssueKind;
  messages: string[];
}

interface EcoImportPreviewRow {
  excel_row: number;
  source_item: number | null;
  eco: string | null;
  action: 'NEW' | 'UPDATE' | 'DUPLICATE' | 'ERROR' | 'CONFLICT';
  data: Record<string, unknown>;
  warnings: string[];
  errors: string[];
  existing?: {
    id?: string;
    item?: number;
    eco?: string | null;
    obu?: string | null;
    product?: string | null;
    owner?: string | null;
    status?: string | null;
  } | null;
}

interface EcoImportPreview {
  total_rows: number;
  new_rows: number;
  update_rows: number;
  duplicate_rows: number;
  warning_rows: number;
  conflict_rows: number;
  error_rows: number;
  can_import: boolean;
  preview_limit: number;
  preview_mode: 'ALL' | 'ERRORS' | 'PRIORITIZED' | 'FILTERED';
  preview_filter: string;
  preview_page: number;
  preview_pages_total: number;
  preview_has_more: boolean;
  preview_rows_total: number;
  preview_rows_count: number;
  preview_truncated: boolean;
  rows: EcoImportPreviewRow[];
}


@Component({
  templateUrl: './eco-control.component.html',
  styleUrls: ['./eco-control.component.css'],
})
export class EcoControlComponent
  implements OnInit, OnDestroy {

  private readonly api =
    inject(ApiService);

  readonly permissions =
    inject(EcoPermissionService);

  readonly fieldTypes =
    FIELD_TYPES;


  // =====================================================
  // COLUNAS
  // =====================================================

  columnGroups:
    readonly EcoColumnGroup[] = [];

  columns:
    readonly EcoColumn[] = [];

  hiddenColumns =
    new Set<string>();


  // =====================================================
  // DADOS
  // =====================================================

  rows: Eco[] = [];

  total = 0;

  page = 1;

  pageSize = 25;


  // =====================================================
  // OWNERS CONFIGURADOS
  // =====================================================

  ownerOptions: string[] = [];

  ownerGroupMap:
    Record<string, string> = {};


  // =====================================================
  // ESTADOS
  // =====================================================

  loading = false;

  loadError = '';

  cellError = '';

  exporting = false;

  creatingEco = false;


  // =====================================================
  // IMPORTAÇÃO XLSX
  // =====================================================

  importModalOpen = false;

  importFile: File | null = null;
  replacementEnabled = false;
  replacementOpen = false;
  replacementOperation: 'analyzing' | 'paging' | 'replacing' | null = null;
  replacementFile: File | null = null;
  replacementPreview: EcoReplacementPreview | null = null;
  replacementPage = 1;
  replacementConfirmation = '';
  replacementBackup = false;
  replacementError = '';
  replacementResult: EcoReplacementResult | null = null;
  replacementFilter: 'Todos' | ReplacementIssueKind = 'Todos';
  replacementDiagnostics: ReplacementDiagnostic[] = [];
  visibleReplacementDiagnostics: ReplacementDiagnostic[] = [];
  readonly replacementNumber = new Intl.NumberFormat('pt-BR');
  private readonly replacementPages = new Map<number, ReplacementDiagnostic[]>();
  private replacementDialogElement?: HTMLElement;
  private replacementTrigger?: HTMLElement;

  @ViewChild('replacementDialog')
  set replacementDialog(dialog: ElementRef<HTMLElement> | undefined) {
    this.replacementDialogElement = dialog?.nativeElement;
    if (dialog) queueMicrotask(() => this.replacementDialogElement?.focus());
  }

  get replacementBusy(): boolean {
    return this.replacementOperation !== null;
  }

  get canConfirmReplacement(): boolean {
    return this.permissions.isAdmin && this.replacementEnabled && this.replacementOpen
      && !!this.replacementFile && !!this.replacementPreview?.can_replace
      && !!this.replacementPreview.preview_token && !this.replacementBusy
      && !this.replacementResult && this.replacementBackup
      && this.replacementConfirmation === 'SUBSTITUIR';
  }

  get replacementDiagnosticTotal(): number {
    const preview = this.replacementPreview;
    return preview ? preview.error_rows + preview.duplicate_rows + preview.warning_rows : 0;
  }

  importPreview: EcoImportPreview | null = null;

  importPreviewClassification = 'PRIORITIZED';

  importResult: any = null;

  previewingImport = false;

  importingFile = false;

  importError = '';

  importSuccess = '';


  // =====================================================
  // BUSCA
  // =====================================================

  search = '';


  // =====================================================
  // FILTROS
  // =====================================================

  columnFilters:
    Record<string, string> = {};

  filterDrafts:
    Record<string, string> = {};

  openFilterKey:
    string | null = null;

  showColumns = false;

  readonly monthFilterOptions = [
  'JAN',
  'FEV',
  'MAR',
  'ABR',
  'MAI',
  'JUN',
  'JUL',
  'AGO',
  'SET',
  'OUT',
  'NOV',
  'DEZ',
];


  // =====================================================
  // LINHA SELECIONADA
  // =====================================================

  selectedRow: Eco | null = null;

  selectedRowIds = new Set<string>();

  deletingSelected = false;


  // =====================================================
  // DRAWER
  // =====================================================

  viewingRow: Eco | null = null;

  drawerEditing = false;

  drawerSaving = false;

  drawerError = '';

  drawerSuccess = '';

  drawerDraft:
    Record<string, any> = {};


  // =====================================================
  // EDIÇÃO INLINE
  // =====================================================

  cellSaving =
    new Set<string>();


  // =====================================================
  // INIT
  // =====================================================

  private readonly document = inject(DOCUMENT);
  private readonly destroyed$ = new Subject<void>();
  private listRequest?: Subscription;
  private listInFlight = false;
  private initialLoadComplete = false;
  private readonly knownEcoIds = new Set<string>();
  readonly highlightedEcoIds = new Set<string>();
  private readonly highlightTimers = new Map<string, ReturnType<typeof setTimeout>>();

  private refreshPaused(): boolean {
    return this.drawerEditing || this.drawerSaving || this.cellSaving.size > 0
      || this.creatingEco || this.deletingSelected || this.importingFile || this.replacementOpen
      || !!this.document.activeElement?.closest('.eco-table input, .eco-table textarea, .eco-table select');
  }

  private rememberRows(rows: Eco[]): void {
    for (const row of rows) {
      if (this.initialLoadComplete && !this.knownEcoIds.has(row.id)) {
        this.highlightedEcoIds.add(row.id);
        this.highlightTimers.set(row.id, setTimeout(() => {
          this.highlightedEcoIds.delete(row.id);
          this.highlightTimers.delete(row.id);
        }, 4000));
      }
      this.knownEcoIds.add(row.id);
    }
    this.initialLoadComplete = true;
  }

  ngOnDestroy(): void {
    this.destroyed$.next();
    this.destroyed$.complete();
    for (const timer of this.highlightTimers.values()) {
      clearTimeout(timer);
    }
    this.highlightTimers.clear();
    this.highlightedEcoIds.clear();
    this.knownEcoIds.clear();
  }

  ngOnInit(): void {
    interval(3000).pipe(takeUntil(this.destroyed$)).subscribe(() => {
      if (this.initialLoadComplete && !this.listInFlight && !this.refreshPaused()) {
        this.load(true);
      }
    });


    this.loadOwnerOptions();

    this.permissions
      .load()
      .pipe(takeUntil(this.destroyed$))
      .subscribe({

        next: () => {

          this.applyPermissions();
          if (this.permissions.isAdmin) {
            this.api.get<{ enabled: boolean }>('/ecos/base-replacement/availability')
              .pipe(takeUntil(this.destroyed$))
              .subscribe({
                next: response => this.replacementEnabled = response.enabled,
                error: () => this.replacementEnabled = false,
              });
          }

          this.load();
        },

        error: error => {

          console.error(
            'Erro ao carregar permissões:',
            error,
          );

          this.applyPermissions();

          this.load();
        },
      });
  }


  // =====================================================
  // PERMISSÕES
  // =====================================================

  private applyPermissions(): void {

    this.columnGroups =
      COLUMN_GROUPS

        .map(group => ({

          ...group,

          columns:
            group.columns.filter(
              column =>
                this.permissions
                  .canView(
                    column.key
                  )
            ),
        }))

        .filter(
          group =>
            group.columns.length > 0
        );


    this.columns =
      this.columnGroups
        .flatMap(
          group =>
            group.columns
        );


    for (
      const key
      of Array.from(
        this.hiddenColumns
      )
    ) {

      const exists =
        this.columns.some(
          column =>
            column.key === key
        );


      if (!exists) {

        this.hiddenColumns
          .delete(
            key
          );
      }
    }


    const allowedKeys =
      new Set(
        this.columns.map(
          column =>
            column.key
        )
      );


    for (
      const key
      of Object.keys(
        this.columnFilters
      )
    ) {

      if (
        !allowedKeys.has(
          key
        )
      ) {

        delete this.columnFilters[
          key
        ];
      }
    }


    for (
      const key
      of Object.keys(
        this.filterDrafts
      )
    ) {

      if (
        !allowedKeys.has(
          key
        )
      ) {

        delete this.filterDrafts[
          key
        ];
      }
    }
  }


  // =====================================================
  // CARREGAR ECOS
  // =====================================================

  load(silent = false): void {
    if (silent && (this.listInFlight || this.refreshPaused())) {
      return;
    }
    // Explicit navigation supersedes an older query, including background refresh.
    this.listRequest?.unsubscribe();
    this.listInFlight = true;
    if (!silent) {
      this.loading = true;
      this.loadError = '';
      this.cellError = '';
    }


    this.listRequest = this.api
      .get<any>(
        '/ecos',
        {
          page:
            this.page,

          page_size:
            this.pageSize,

          search:
            this.search,

          column_filters:
            this.columnFiltersParam(),
        },
      )
      .pipe(finalize(() => {
        this.listInFlight = false;
        if (!silent) this.loading = false;
      }))
      .pipe(takeUntil(this.destroyed$))
      .subscribe({

        next: response => {
          // An editor may have gained focus while the request was in flight.
          if (silent && this.refreshPaused()) return;
          this.rememberRows(response.items);


          this.rows =
            response.items;

          this.total =
            response.total;


          if (this.selectedRow) {

            const selected =
              this.rows.find(
                row =>
                  row.id ===
                  this.selectedRow?.id
              );


            this.selectedRow =
              selected || (silent ? this.selectedRow : null);
          }


          if (
            this.viewingRow
            &&
            !this.drawerEditing
          ) {

            const updated =
              this.rows.find(
                row =>
                  row.id ===
                  this.viewingRow?.id
              );


            if (updated) {

              this.viewingRow =
                updated;
            }
          }


          this.loading = false;
        },


        error: error => {

          console.error(
            'Erro ao carregar ECOs:',
            error,
          );


          if (silent) return;

          this.loadError =
            'Não foi possível carregar as ECOs. Tente novamente.';


          this.loading = false;
        },
      });
  }


  // =====================================================
  // BUSCA
  // =====================================================

  searchEcos(): void {

    this.page = 1;

    this.selectedRow = null;

    this.load();
  }


  // =====================================================
  // FILTROS
  // =====================================================

  applyFilters(): void {

    this.page = 1;

    this.selectedRow = null;

    this.load();
  }


  clearFilters(): void {

    this.columnFilters = {};

    this.filterDrafts = {};

    this.openFilterKey = null;

    this.page = 1;

    this.selectedRow = null;

    this.load();
  }


  get hasActiveFilters():
    boolean {

    return (
      Object.keys(
        this.columnFilters
      ).length > 0
    );
  }


  // =====================================================
  // FILTROS NO CABEÇALHO
  // =====================================================

  isFilterableColumn(
    _column: EcoColumn,
  ): boolean {

    return true;
  }


  toggleColumnFilter(
    columnKey: string,
    event: Event,
  ): void {

    event.stopPropagation();


    if (
      this.openFilterKey ===
      columnKey
    ) {

      this.openFilterKey = null;

      return;
    }


    this.filterDrafts[
      columnKey
    ] =
      this.columnFilters[
        columnKey
      ] ?? '';


    this.openFilterKey =
      columnKey;
  }


  getFilterValue(
    columnKey: string,
  ): string {

    return (
      this.columnFilters[
        columnKey
      ]
      ??
      ''
    );
  }


  getFilterOptions(
    columnKey: string,
  ): readonly string[] {

    const column =
      this.columns.find(
        item =>
          item.key ===
          columnKey
      );


    if (!column) {

      return [];
    }


    if (
      column.key ===
      'month'
    ) {

      return (
        this.monthFilterOptions
      );
    }


    if (
      column.key ===
      'owner'
      &&
      this.ownerOptions.length > 0
    ) {

      return (
        this.ownerOptions
      );
    }


    if (
      column.type ===
      FIELD_TYPES.BOOL_YN
      ||
      column.type ===
      FIELD_TYPES.CALC_BOOL
    ) {

      return (
        YES_NO_OPTIONS
      );
    }


    if (
      column.options
      &&
      column.options.length > 0
    ) {

      return (
        column.options
      );
    }


    return [];
  }


  hasFilterOptions(
    columnKey: string,
  ): boolean {

    return (
      this.getFilterOptions(
        columnKey
      ).length > 0
    );
  }


  getFilterInputType(
    column: EcoColumn,
  ): 'text' | 'date' | 'number' {

    if (
      column.type ===
      FIELD_TYPES.DATE
    ) {

      return 'date';
    }


    if (
      column.type ===
      FIELD_TYPES.CALC_NUMBER
      ||
      column.key ===
      'item'
    ) {

      return 'number';
    }


    return 'text';
  }


  getFilterPlaceholder(
    column: EcoColumn,
  ): string {

    if (
      column.type ===
      FIELD_TYPES.DATE
    ) {

      return '';
    }


    if (
      column.type ===
      FIELD_TYPES.CALC_NUMBER
      ||
      column.key ===
      'item'
    ) {

      return 'Digite o valor';
    }


    return (
      `Buscar em ${column.label}`
    );
  }


  setColumnFilter(
    columnKey: string,
    value: string,
  ): void {

    const normalized =
      String(
        value ?? ''
      ).trim();


    if (normalized) {

      this.columnFilters[
        columnKey
      ] = normalized;

    } else {

      delete this.columnFilters[
        columnKey
      ];
    }


    this.filterDrafts[
      columnKey
    ] = normalized;


    this.openFilterKey = null;

    this.applyFilters();
  }


  applyColumnFilter(
    columnKey: string,
  ): void {

    const value =
      this.filterDrafts[
        columnKey
      ] ?? '';


    this.setColumnFilter(
      columnKey,
      value,
    );
  }


  clearColumnFilter(
    columnKey: string,
  ): void {

    delete this.columnFilters[
      columnKey
    ];

    delete this.filterDrafts[
      columnKey
    ];


    this.openFilterKey = null;

    this.applyFilters();
  }


  filterEmpty(
    columnKey: string,
  ): void {

    this.setColumnFilter(
      columnKey,
      '__empty__',
    );
  }


  filterNotEmpty(
    columnKey: string,
  ): void {

    this.setColumnFilter(
      columnKey,
      '__not_empty__',
    );
  }


  private columnFiltersParam():
    string | undefined {

    const activeFilters =
      Object.fromEntries(

        Object.entries(
          this.columnFilters
        )

          .filter(
            ([
              key,
              value,
            ]) => {

              return (
                !!key
                &&
                value !== null
                &&
                value !== undefined
                &&
                String(
                  value
                ).trim() !== ''
              );
            }
          )
      );


    if (
      Object.keys(
        activeFilters
      ).length === 0
    ) {

      return undefined;
    }


    return JSON.stringify(
      activeFilters
    );
  }


  // =====================================================
  // COLUNAS VISÍVEIS
  // =====================================================

  get visibleColumns():
    readonly EcoColumn[] {

    return this.columns.filter(
      column =>
        !this.hiddenColumns.has(
          column.key
        )
    );
  }


  get visibleColumnGroups():
    readonly EcoColumnGroup[] {

    return this.columnGroups

      .map(group => ({

        ...group,

        columns:
          group.columns.filter(
            column =>
              !this.hiddenColumns
                .has(
                  column.key
                )
          ),
      }))

      .filter(
        group =>
          group.columns.length > 0
      );
  }


  isColumnVisible(
    column: EcoColumn,
  ): boolean {

    return (
      !this.hiddenColumns.has(
        column.key
      )
    );
  }


  toggleColumn(
    column: EcoColumn,
  ): void {

    if (
      this.hiddenColumns.has(
        column.key
      )
    ) {

      this.hiddenColumns.delete(
        column.key
      );

    } else {

      this.hiddenColumns.add(
        column.key
      );
    }
  }


  // =====================================================
  // SELEÇÃO DA LINHA
  // =====================================================

  isRowSelected(
    row: Eco,
  ): boolean {

    return (
      this.selectedRow?.id ===
      row.id
    );
  }


  selectRow(
    row: Eco,
  ): void {

    if (
      this.selectedRow?.id ===
      row.id
    ) {

      this.selectedRow = null;

      return;
    }


    this.selectedRow =
      row;
  }


  isRowChecked(
    row: Eco,
  ): boolean {

    return this.selectedRowIds
      .has(
        row.id
      );
  }


  get areAllCurrentPageRowsSelected():
    boolean {

    return (
      this.rows.length > 0
      &&
      this.rows.every(
        row => this.selectedRowIds.has(row.id)
      )
    );
  }


  get isCurrentPageSelectionIndeterminate():
    boolean {

    const selectedCount =
      this.rows.filter(
        row => this.selectedRowIds.has(row.id)
      ).length;


    return (
      selectedCount > 0
      &&
      selectedCount < this.rows.length
    );
  }


  toggleCurrentPageSelection(
    checked: boolean,
  ): void {

    for (const row of this.rows) {

      if (checked) {

        this.selectedRowIds.add(row.id);

      } else {

        this.selectedRowIds.delete(row.id);
      }
    }
  }


  toggleRowChecked(
    row: Eco,
    checked: boolean,
  ): void {

    if (checked) {

      this.selectedRowIds
        .add(
          row.id
        );

    } else {

      this.selectedRowIds
        .delete(
          row.id
        );
    }
  }


  get selectedRowsCount():
    number {

    return (
      this.selectedRowIds.size
    );
  }


  get selectedItem():
    number | null {

    return (
      this.selectedRow?.item ??
      null
    );
  }


  // =====================================================
  // ADICIONAR ECO
  // =====================================================

  get addEcoLabel():
    string {

    if (
      !this.selectedRow
    ) {

      return 'Adicionar ECO';
    }


    return (
      `Adicionar ECO abaixo do item ${this.selectedItem ?? '-'}`
    );
  }


  addEco(): void {

    if (
      !this.permissions
        .canCreateEco
    ) {

      return;
    }


    if (
      this.creatingEco
    ) {

      return;
    }


    this.creatingEco = true;

    this.cellError = '';


    const referenceRow =
      this.selectedRow;


    const endpoint =
      referenceRow
        ? `/ecos/${referenceRow.id}/after`
        : '/ecos';


    this.api
      .post<Eco>(
        endpoint,
        {},
      )
      .pipe(takeUntil(this.destroyed$))
      .subscribe({

        next: created => {

          this.creatingEco = false;

          this.selectedRow =
            created;


          if (
            !referenceRow
          ) {

            this.page = 1;
          }


          this.load();
        },


        error: error => {

          console.error(
            'Erro ao adicionar ECO:',
            error,
          );


          this.creatingEco = false;


          const detail =
            error.error?.detail;


          this.cellError =
            typeof detail === 'string'
              ? detail
              : 'Não foi possível adicionar a ECO.';
        },
      });
  }


  // =====================================================
  // DRAWER
  // =====================================================

  openDetails(
    row: Eco,
  ): void {

    this.viewingRow =
      row;

    this.drawerEditing =
      false;

    this.drawerSaving =
      false;

    this.drawerError = '';

    this.drawerSuccess = '';

    this.drawerDraft = {};
  }


  closeDetails(): void {

    if (
      this.drawerSaving
    ) {

      return;
    }


    this.viewingRow =
      null;

    this.drawerEditing =
      false;

    this.drawerError = '';

    this.drawerSuccess = '';

    this.drawerDraft = {};
  }


  // =====================================================
  // DRAWER - PERMISSÃO DE EDIÇÃO
  // =====================================================

  get canEditDrawer(): boolean {

    return this.columns.some(
      column =>
        this.isColumnEditable(
          column
        )
    );
  }


  // =====================================================
  // DRAWER - INICIAR EDIÇÃO
  // =====================================================

  startDrawerEdit(): void {

    if (
      !this.viewingRow
      ||
      !this.canEditDrawer
    ) {

      return;
    }


    this.drawerError = '';

    this.drawerSuccess = '';


    this.drawerDraft =
      this.buildDrawerDraft(
        this.viewingRow
      );


    this.drawerEditing =
      true;
  }


  // =====================================================
  // DRAWER - CANCELAR EDIÇÃO
  // =====================================================

  cancelDrawerEdit(): void {

    if (
      this.drawerSaving
    ) {

      return;
    }


    this.drawerEditing =
      false;

    this.drawerError = '';

    this.drawerSuccess = '';

    this.drawerDraft = {};
  }


  // =====================================================
  // DRAWER - CRIAR RASCUNHO
  // =====================================================

  private buildDrawerDraft(
    row: Eco,
  ): Record<string, any> {

    const draft:
      Record<string, any> = {};


    for (
      const column
      of this.columns
    ) {

      const value =
        row?.[column.key];


      draft[column.key] =
        value === null ||
        value === undefined
          ? ''
          : value;
    }


    return draft;
  }


  // =====================================================
  // DRAWER - VALOR
  // =====================================================

  drawerValue(
    column: EcoColumn,
  ): any {

    if (
      this.drawerEditing
    ) {

      return (
        this.drawerDraft[
          column.key
        ] ?? ''
      );
    }


    return (
      this.viewingRow?.[
        column.key
      ] ?? ''
    );
  }


  // =====================================================
  // DRAWER - ALTERAR VALOR
  // =====================================================

  setDrawerValue(
    column: EcoColumn,
    value: any,
  ): void {

    if (
      !this.drawerEditing
      ||
      !this.isColumnEditable(
        column
      )
    ) {

      return;
    }


    this.drawerDraft[
      column.key
    ] = value;


    if (
      column.key === 'owner'
    ) {

      const owner = String(
        value ?? ''
      ).trim();

      const mappedGroup =
        this.ownerGroupMap[
          owner
        ];

      if (mappedGroup) {

        this.drawerDraft[
          'group'
        ] = mappedGroup;
      }
    }
  }


  // =====================================================
  // DRAWER - DETECTAR ALTERAÇÕES
  // =====================================================

  get drawerHasChanges(): boolean {

    if (
      !this.drawerEditing
      ||
      !this.viewingRow
    ) {

      return false;
    }


    return this.columns.some(
      column => {

        if (
          !this.isColumnEditable(
            column
          )
        ) {

          return false;
        }


        const oldValue =
          this.viewingRow?.[
            column.key
          ] ?? '';


        const newValue =
          this.drawerDraft[
            column.key
          ] ?? '';


        return (
          String(oldValue)
          !==
          String(newValue)
        );
      }
    );
  }


  // =====================================================
  // DRAWER - SALVAR ALTERAÇÕES
  // =====================================================

  saveDrawerChanges(): void {

    if (
      !this.viewingRow
      ||
      !this.drawerEditing
      ||
      this.drawerSaving
    ) {

      return;
    }


    const changes:
      Record<string, any> = {};


    for (
      const column
      of this.columns
    ) {

      if (
        !this.isColumnEditable(
          column
        )
      ) {

        continue;
      }


      const previousValue =
        this.viewingRow?.[
          column.key
        ] ?? null;


      let newValue =
        this.drawerDraft[
          column.key
        ];


      if (
        newValue === ''
      ) {

        newValue = null;
      }


      if (
        String(
          previousValue ?? ''
        )
        ===
        String(
          newValue ?? ''
        )
      ) {

        continue;
      }


      changes[
        column.key
      ] = newValue;
    }


    if (
      Object.keys(
        changes
      ).length === 0
    ) {

      this.drawerEditing =
        false;

      this.drawerDraft = {};

      this.drawerSuccess =
        'Nenhuma alteração foi realizada.';

      return;
    }


    const id =
      this.viewingRow?.id;


    this.drawerSaving =
      true;

    this.drawerError = '';

    this.drawerSuccess = '';


    this.api
      .patch<Eco>(
        `/ecos/${id}`,
        changes,
      )
      .pipe(takeUntil(this.destroyed$))
      .subscribe({

        next: updated => {

          this.drawerSaving =
            false;


          this.viewingRow =
            updated;


          const row =
            this.rows.find(
              item =>
                item.id === id
            );


          if (row) {

            Object.assign(
              row,
              updated
            );
          }


          if (
            this.selectedRow?.id
            === id
          ) {

            this.selectedRow =
              row || updated;
          }


          this.drawerEditing =
            false;

          this.drawerDraft = {};

          this.drawerSuccess =
            'Alterações salvas com sucesso.';
        },


        error: error => {

          console.error(
            'Erro ao salvar alterações da ECO:',
            error,
          );


          this.drawerSaving =
            false;


          const detail =
            error.error?.detail;


          this.drawerError =
            typeof detail === 'string'
              ? detail
              : 'Não foi possível salvar as alterações.';
        },
      });
  }


  // =====================================================
  // OWNERS
  // =====================================================

  loadOwnerOptions(): void {

    this.api
      .get<
        {
          owner: string;
          group: string;
        }[]
      >(
        '/settings/owner-options'
      )
      .pipe(takeUntil(this.destroyed$))
      .subscribe({

        next: items => {

          this.ownerOptions =
            items

              .map(
                item =>
                  item.owner
              )

              .filter(
                owner =>
                  !!owner
              );


          this.ownerGroupMap =
            Object.fromEntries(
              items
                .filter(
                  item =>
                    !!item.owner
                    &&
                    !!item.group
                )
                .map(
                  item => [
                    item.owner,
                    item.group,
                  ]
                )
            );
        },


        error: error => {

          console.error(
            'Erro ao carregar owners:',
            error,
          );

          this.ownerOptions = [];

          this.ownerGroupMap = {};
        },
      });
  }


  isOwnerColumn(
    column: EcoColumn,
  ): boolean {

    return (
      column.key ===
      'owner'
    );
  }


  // =====================================================
  // STATUS
  // =====================================================

  statusClass(
    status: string | null | undefined,
  ): string {

    const normalized =
      String(
        status || ''
      )
        .trim()
        .toUpperCase();


    switch (normalized) {

      case 'RELEASED':
        return 'status-released';

      case 'CANCELLED':
        return 'status-cancelled';

      case 'REJECTED':
        return 'status-rejected';

      case 'WORKING':
        return 'status-working';

      case 'ON HOLD':
        return 'status-hold';

      case 'PROCESSING':
        return 'status-processing';

      default:
        return 'status-default';
    }
  }


  // =====================================================
  // EDITABILIDADE
  // =====================================================

  isColumnEditable(
    column: EcoColumn,
  ): boolean {

    if (
      isCalculatedField(
        column
      )
    ) {

      return false;
    }


    return (
      this.permissions
        .canEdit(
          column.key
        )
    );
  }


  isCellSaving(
    row: Eco,
    column: EcoColumn,
  ): boolean {

    const key =
      `${row.id}:${column.key}`;


    return (
      this.cellSaving.has(
        key
      )
    );
  }


  // =====================================================
  // EDIÇÃO INLINE
  // =====================================================

  updateCell(
    row: Eco,
    column: EcoColumn,
    event: Event,
  ): void {

    if (
      !this.isColumnEditable(
        column
      )
    ) {

      return;
    }


    const element =
      event.target as
        HTMLInputElement |
        HTMLSelectElement |
        HTMLTextAreaElement;


    const rawValue =
      element.value;


    const value =
      rawValue === ''
        ? null
        : rawValue;


    const previousValue =
      row[column.key] ??
      null;


    if (
      String(
        previousValue ?? ''
      )
      ===
      String(
        value ?? ''
      )
    ) {

      return;
    }


    const cellKey =
      `${row.id}:${column.key}`;


    this.cellSaving.add(
      cellKey
    );


    this.cellError = '';


    this.api
      .patch<Eco>(
        `/ecos/${row.id}`,
        {
          [column.key]:
            value,
        },
      )
      .pipe(takeUntil(this.destroyed$))
      .subscribe({

        next: updated => {

          Object.assign(
            row,
            updated
          );


          if (
            this.viewingRow?.id ===
            row.id
          ) {

            this.viewingRow =
              row;
          }


          if (
            this.selectedRow?.id ===
            row.id
          ) {

            this.selectedRow =
              row;
          }


          this.cellSaving.delete(
            cellKey
          );
        },


        error: error => {

          console.error(
            'Erro ao atualizar campo:',
            error,
          );


          this.cellSaving.delete(
            cellKey
          );


          const detail =
            error.error?.detail;


          this.cellError =
            typeof detail === 'string'
              ? detail
              : 'Não foi possível atualizar o campo.';


          element.value =
            previousValue === null ||
            previousValue === undefined
              ? ''
              : String(
                  previousValue
                );
        },
      });
  }


  // =====================================================
  // EXCLUIR ECO
  // =====================================================

  remove(
    row: Eco,
  ): void {

    if (
      !this.permissions
        .isAdmin
    ) {

      return;
    }


    const identifier =
      row.eco ||
      row.item;


    const confirmed =
      confirm(
        `Excluir ECO ${identifier}?`
      );


    if (!confirmed) {

      return;
    }


    this.api
      .delete(
        `/ecos/${row.id}`,
      )
      .pipe(takeUntil(this.destroyed$))
      .subscribe({

        next: () => {

          this.selectedRowIds
            .delete(
              row.id
            );

          if (
            this.selectedRow?.id ===
            row.id
          ) {

            this.selectedRow =
              null;
          }


          if (
            this.viewingRow?.id ===
            row.id
          ) {

            this.viewingRow =
              null;

            this.drawerEditing =
              false;

            this.drawerDraft = {};
          }


          this.load();
        },


        error: error => {

          console.error(
            'Erro ao excluir ECO:',
            error,
          );


          const detail =
            error.error?.detail;


          this.cellError =
            typeof detail === 'string'
              ? detail
              : 'Não foi possível excluir a ECO.';
        },
      });
  }


  openReplacement(trigger: HTMLElement): void {
    if (this.replacementOpen || this.replacementBusy) return;
    this.replacementTrigger = trigger;
    this.replacementResult = null;
    this.replacementFile = null;
    this.resetReplacementPreview();
    this.replacementOpen = true;
  }

  closeReplacement(): void {
    if (!this.replacementOpen || this.replacementBusy) return;
    this.replacementOpen = false;
    this.replacementFile = null;
    this.resetReplacementPreview();
    this.replacementResult = null;
    this.replacementTrigger?.focus();
    this.replacementTrigger = undefined;
  }

  @HostListener('document:keydown.escape', ['$event'])
  onReplacementEscape(event: KeyboardEvent): void {
    if (!this.replacementOpen) return;
    event.preventDefault();
    this.closeReplacement();
  }

  @HostListener('document:keydown.tab', ['$event'])
  keepReplacementFocus(event: KeyboardEvent): void {
    const dialog = this.replacementDialogElement;
    if (!dialog || !this.replacementOpen) return;

    const controls = Array.from(dialog.querySelectorAll<HTMLElement>(
      'button:enabled, input:enabled, select:enabled, [tabindex="0"]',
    )).filter(control => control.getClientRects().length > 0);
    const active = this.document.activeElement;
    const first = controls[0];
    const last = controls[controls.length - 1];

    if (!controls.some(control => control === active) || active === (event.shiftKey ? first : last)) {
      event.preventDefault();
      (event.shiftKey ? last ?? dialog : first ?? dialog).focus();
    }
  }

  selectReplacementFile(event: Event): void {
    if (this.replacementBusy) return;
    this.replacementFile = (event.target as HTMLInputElement).files?.[0] ?? null;
    this.resetReplacementPreview();
  }

  private resetReplacementPreview(): void {
    this.replacementPreview = null;
    this.replacementPage = 1;
    this.replacementPages.clear();
    this.replacementDiagnostics = [];
    this.setReplacementFilter('Todos');
    this.replacementConfirmation = '';
    this.replacementBackup = false;
    this.replacementError = '';
  }

  previewReplacement(): void {
    if (!this.replacementFile || this.replacementBusy || this.replacementResult) return;
    this.resetReplacementPreview();
    this.requestReplacementPage(1, 'analyzing');
  }

  goToReplacementPage(page: number): void {
    if (this.replacementBusy || !this.replacementPreview ||
        page < 1 || page > this.replacementPreview.issue_pages) return;

    const cached = this.replacementPages.get(page);
    if (cached) {
      this.showReplacementPage(page, cached);
      return;
    }
    this.requestReplacementPage(page, 'paging');
  }

  setReplacementFilter(filter: 'Todos' | ReplacementIssueKind): void {
    this.replacementFilter = filter;
    this.visibleReplacementDiagnostics = filter === 'Todos'
      ? this.replacementDiagnostics
      : this.replacementDiagnostics.filter(diagnostic => diagnostic.kind === filter);
  }

  private showReplacementPage(page: number, diagnostics: ReplacementDiagnostic[]): void {
    this.replacementPage = page;
    this.replacementDiagnostics = diagnostics;
    this.setReplacementFilter(this.replacementFilter);
  }

  private requestReplacementPage(page: number, operation: 'analyzing' | 'paging'): void {
    if (!this.replacementFile) return;
    const data = new FormData();
    data.append('file', this.replacementFile);
    this.replacementOperation = operation;
    this.replacementError = '';
    this.api.post<EcoReplacementPreview>('/ecos/base-replacement/preview', data, { page })
      .pipe(takeUntil(this.destroyed$), finalize(() => this.replacementOperation = null))
      .subscribe({
        next: preview => {
          if (operation === 'analyzing') this.replacementPreview = preview;
          const diagnostics = this.groupReplacementDiagnostics(preview.issues);
          this.replacementPages.set(page, diagnostics);
          this.showReplacementPage(page, diagnostics);
        },
        error: error => this.replacementError = this.replacementErrorMessage(error, false),
      });
  }

  private groupReplacementDiagnostics(issues: EcoReplacementPreview['issues']): ReplacementDiagnostic[] {
    const errors: ReplacementDiagnostic[] = [];
    const duplicates: ReplacementDiagnostic[] = [];
    const warnings: ReplacementDiagnostic[] = [];
    const duplicateMessage = 'Registro duplicado na planilha.';

    for (const issue of issues) {
      const messages = issue.errors.filter(message => message !== duplicateMessage);
      if (messages.length) errors.push({ excelRow: issue.excel_row, kind: 'Erro', messages });
      if (issue.errors.includes(duplicateMessage)) {
        duplicates.push({ excelRow: issue.excel_row, kind: 'Duplicidade', messages: [duplicateMessage] });
      }
      if (issue.warnings.length) {
        warnings.push({ excelRow: issue.excel_row, kind: 'Aviso', messages: issue.warnings });
      }
    }
    return [...errors, ...duplicates, ...warnings];
  }

  confirmReplacement(body: HTMLElement): void {
    const token = this.replacementPreview?.preview_token;
    if (!this.canConfirmReplacement || !this.replacementFile || !token) return;

    const data = new FormData();
    data.append('file', this.replacementFile);
    data.append('preview_token', token);
    data.append('confirmation', this.replacementConfirmation);
    data.append('backup_confirmed', String(this.replacementBackup));
    this.replacementOperation = 'replacing';
    this.replacementError = '';
    this.replacementDialogElement?.focus();
    body.scrollTop = 0;
    this.api.post<EcoReplacementResult>('/ecos/base-replacement/confirm', data)
      .pipe(takeUntil(this.destroyed$), finalize(() => this.replacementOperation = null))
      .subscribe({
        next: result => {
          this.replacementResult = result;
          body.scrollTop = 0;
          this.selectedRowIds.clear();
          this.selectedRow = null;
          this.viewingRow = null;
          this.drawerEditing = false;
          this.drawerDraft = {};
          this.page = 1;
          this.load();
        },
        error: error => {
          if (this.replacementPreview) this.replacementPreview.preview_token = null;
          this.replacementConfirmation = '';
          this.replacementBackup = false;
          this.replacementError = this.replacementErrorMessage(error, true);
          body.scrollTop = 0;
        },
      });
  }

  private replacementErrorMessage(error: HttpErrorResponse, confirming: boolean): string {
    const detail = error.error?.detail;
    if (confirming && error.error?.rolled_back === true) {
      return 'Não foi possível concluir a substituição. A base anterior foi preservada.';
    }
    if (confirming && (error.status === 0 || error.status === 408 || error.status >= 500 ||
        (error.status >= 200 && error.status < 300))) {
      return 'Não foi possível confirmar o resultado da substituição. Verifique a base e o histórico antes de tentar novamente.';
    }
    if (typeof detail === 'string') return detail;
    return confirming
      ? 'Não foi possível concluir a substituição. Analise a planilha novamente para gerar uma nova prévia.'
      : 'Não foi possível carregar a análise da planilha. Verifique o arquivo e a conexão com a API.';
  }

  deleteSelectedEcos(): void {

    if (
      !this.permissions.isAdmin
      || this.selectedRowsCount === 0
      || this.deletingSelected
    ) {
      return;
    }

    const confirmed =
      window.confirm(
        `Excluir ${this.selectedRowsCount} ECO(s) selecionada(s)?`
      );

    if (!confirmed) {
      return;
    }

    this.deletingSelected = true;
    this.cellError = '';

    this.api
      .post<{
        deleted_rows: number;
      }>(
        '/ecos/bulk-delete',
        {
          ids:
            Array.from(
              this.selectedRowIds
            ),
        },
      )
      .pipe(takeUntil(this.destroyed$))
      .subscribe({
        next: () => {
          this.deletingSelected =
            false;

          this.selectedRowIds
            .clear();

          this.selectedRow =
            null;

          this.viewingRow =
            null;

          this.page = 1;

          this.load();
        },
        error: error => {
          console.error(
            'Erro ao excluir ECOs selecionadas:',
            error,
          );

          this.deletingSelected =
            false;

          const detail =
            error?.error?.detail;

          this.cellError =
            typeof detail === 'string'
              ? detail
              : (
                  'Não foi possível excluir '
                  +
                  'as ECOs selecionadas.'
                );
        },
      });
  }


  // =====================================================
  // IMPORTAÇÃO XLSX - ABRIR
  // =====================================================

  openImportModal(): void {

    if (
      !this.permissions.canBulkEdit
    ) {
      return;
    }

    this.importModalOpen = true;

    this.importFile = null;
    this.importPreview = null;
    this.importResult = null;

    this.importError = '';
    this.importSuccess = '';
  }


  closeImportModal(): void {

    if (
      this.previewingImport
      ||
      this.importingFile
    ) {
      return;
    }

    this.importModalOpen = false;
    this.importFile = null;
    this.importPreview = null;
    this.importResult = null;
    this.importError = '';
    this.importSuccess = '';
  }


  onImportFileSelected(
    event: Event,
  ): void {
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0] ?? null;

    this.importFile = null;
    this.importPreview = null;
    this.importResult = null;
    this.importError = '';
    this.importSuccess = '';

    if (!file) {
      return;
    }

    if (!file.name.toLowerCase().endsWith('.xlsx')) {
      this.importError = 'Formato inválido. Envie um arquivo .xlsx.';
      input.value = '';
      return;
    }

    if (file.size === 0) {
      this.importError = 'O arquivo enviado está vazio.';
      input.value = '';
      return;
    }

    if (file.size > 500 * 1024 * 1024) {
      this.importError = (
        'O arquivo é muito grande. '
        + 'O tamanho máximo permitido é 500 MB. '
        + 'Reduza o tamanho da planilha ou selecione um arquivo menor.'
      );
      input.value = '';
      return;
    }

    this.importFile = file;
  }


  previewImport(): void {
    if (
      !this.importFile
      || this.previewingImport
      || !this.permissions.canBulkEdit
    ) {
      return;
    }

    this.importPreviewClassification = 'PRIORITIZED';
    this.loadImportPreview('PRIORITIZED', 1);
  }


  onImportPreviewClassificationChange(value: string): void {
    this.importPreviewClassification = value;
    this.loadImportPreview(value, 1);
  }


  changeImportPreviewPage(page: number): void {
    if (
      !this.importPreview
      || page < 1
      || page > this.importPreview.preview_pages_total
      || page === this.importPreview.preview_page
    ) {
      return;
    }
    this.loadImportPreview(this.importPreviewClassification, page);
  }


  private loadImportPreview(classification: string, page: number): void {
    if (
      !this.importFile
      || this.previewingImport
      || !this.permissions.canBulkEdit
    ) {
      return;
    }

    const formData = new FormData();
    formData.append('file', this.importFile);
    this.previewingImport = true;
    this.importError = '';
    this.importSuccess = '';

    this.api
      .post<EcoImportPreview>(
        '/ecos/import/preview',
        formData,
        { classification, page },
      )
      .pipe(takeUntil(this.destroyed$))
      .subscribe({
        next: response => {
          this.importPreview = response;
          this.importPreviewClassification = response.preview_filter;
          this.previewingImport = false;
        },
        error: error => {
          console.error('Erro ao analisar planilha:', error);
          this.importError = this.importErrorMessage(
            error,
            'Não foi possível analisar a planilha.',
          );
          this.previewingImport = false;
        },
      });
  }

  confirmImport(): void {

    if (
      !this.importFile
      ||
      !this.importPreview?.can_import
      ||
      this.importingFile
      ||
      !this.permissions.canBulkEdit
    ) {
      return;
    }

    const formData = new FormData();
    formData.append('file', this.importFile);

    this.importingFile = true;
    this.importError = '';
    this.importSuccess = '';

    this.api
      .post<any>(
        '/ecos/import',
        formData,
      )
      .pipe(takeUntil(this.destroyed$))
      .subscribe({
        next: response => {
          this.importResult = response;
          this.importPreview = null;
          this.importSuccess = this.buildImportSuccessMessage(response);
          this.importingFile = false;
          this.load();
        },
        error: error => {
          console.error(
            'Erro ao importar planilha:',
            error,
          );
          this.importError = this.importErrorMessage(
            error,
            'Não foi possível importar a planilha.',
          );
          this.importingFile = false;
        },
      });
  }


  getImportButtonLabel(): string {
    if (this.importingFile) {
      return 'Processando...';
    }

    const preview = this.importPreview;
    if (!preview) {
      return '';
    }

    const errorCount = Number(preview.error_rows) || 0;
    const conflictCount = Number(preview.conflict_rows) || 0;
    const blockers: string[] = [];

    if (errorCount > 0) {
      blockers.push(
        this.countLabel(errorCount, 'erro', 'erros')
      );
    }

    if (conflictCount > 0) {
      blockers.push(
        this.countLabel(conflictCount, 'conflito', 'conflitos')
      );
    }

    if (blockers.length > 0) {
      return `Corrija ${blockers.join(' e ')}`;
    }

    const newCount = Number(preview.new_rows) || 0;
    const updateCount = Number(preview.update_rows) || 0;

    if (newCount > 0 && updateCount > 0) {
      return (
        `Importar ${this.ecoCountLabel(newCount)}`
        + ` e atualizar ${this.ecoCountLabel(updateCount)}`
      );
    }

    if (newCount > 0) {
      return `Importar ${this.ecoCountLabel(newCount)}`;
    }

    if (updateCount > 0) {
      return `Atualizar ${this.ecoCountLabel(updateCount)}`;
    }

    return 'Nenhuma alteração';
  }


  getImportConflictMessage(): string {
    const conflictCount = Number(this.importPreview?.conflict_rows) || 0;
    const conflictLabel = this.countLabel(
      conflictCount,
      'conflito',
      'conflitos',
    );

    return (
      `A prévia encontrou ${conflictLabel}. `
      + 'Confira o ITEM, a ECO informada, o motivo e a linha do Excel '
      + 'na tabela abaixo. A importação está bloqueada.'
    );
  }


  private buildImportSuccessMessage(response: any): string {
    const importedCount = Number(response?.imported_rows) || 0;
    const updatedCount = Number(response?.updated_rows) || 0;
    const messages: string[] = [];

    if (importedCount > 0) {
      messages.push(
        `${this.ecoCountLabel(importedCount)} `
        + `importada${importedCount === 1 ? '' : 's'}`
      );
    }

    if (updatedCount > 0) {
      messages.push(
        `${this.ecoCountLabel(updatedCount)} `
        + `atualizada${updatedCount === 1 ? '' : 's'}`
      );
    }

    return messages.length > 0
      ? `${messages.join(' e ')} com sucesso.`
      : 'Nenhuma alteração encontrada.';
  }


  private ecoCountLabel(count: number): string {
    return `${count} ECO${count === 1 ? '' : 's'}`;
  }


  private countLabel(
    count: number,
    singular: string,
    plural: string,
  ): string {
    return `${count} ${count === 1 ? singular : plural}`;
  }


  private importErrorMessage(
    error: any,
    fallback: string,
  ): string {
    const detail = error?.error?.detail;

    if (typeof detail === 'string') {
      return detail;
    }

    if (typeof detail?.message === 'string') {
      return detail.message;
    }

    const status = error?.status;

    if (status === 413) {
      return (
        'O arquivo é muito grande. '
        + 'O tamanho máximo permitido é 500 MB. '
        + 'Reduza o tamanho da planilha ou selecione um arquivo menor.'
      );
    }

    if (status === 401) {
      return (
        'Sua sessão expirou ou não foi possível autenticar a solicitação. '
        + 'Entre novamente no sistema e tente outra vez.'
      );
    }

    if (status === 403) {
      return (
        'Você não possui permissão para importar planilhas. '
        + 'Entre em contato com um administrador do sistema.'
      );
    }

    if (status === 422) {
      return (
        'Não foi possível validar a planilha. '
        + 'Verifique se o arquivo é .xlsx, possui a aba CTRL GERAL '
        + 'e está no formato esperado.'
      );
    }

    if (status >= 500) {
      return (
        'Ocorreu um erro interno ao processar a planilha. Tente novamente. '
        + 'Se o problema continuar, entre em contato com o responsável '
        + 'pelo sistema.'
      );
    }

    if (status === 0) {
      return (
        'Não foi possível conectar ao servidor. '
        + 'Verifique sua conexão e tente novamente.'
      );
    }

    return fallback;
  }


  // =====================================================
  // EXPORTAÇÃO EXCEL
  // =====================================================

  exportExcel(): void {

    if (
      this.exporting
    ) {

      return;
    }


    this.exporting = true;

    this.cellError = '';


    this.api
      .getBlob(
        '/ecos/export',
        {
          search:
            this.search,

          column_filters:
            this.columnFiltersParam(),
        },
      )
      .pipe(takeUntil(this.destroyed$))
      .subscribe({

        next: blob => {

          const url =
            URL.createObjectURL(
              blob
            );


          const link =
            document.createElement(
              'a'
            );


          const now =
            new Date();


          const year =
            now.getFullYear();


          const month =
            String(
              now.getMonth() + 1
            ).padStart(
              2,
              '0'
            );


          const day =
            String(
              now.getDate()
            ).padStart(
              2,
              '0'
            );


          link.href =
            url;


          link.download =
            `ECO_CONTROL_${year}-${month}-${day}.xlsx`;


          document.body
            .appendChild(
              link
            );


          link.click();


          document.body
            .removeChild(
              link
            );


          URL.revokeObjectURL(
            url
          );


          this.exporting =
            false;
        },


        error: error => {

          console.error(
            'Erro ao exportar Excel:',
            error,
          );


          this.exporting =
            false;


          const detail =
            error.error?.detail;


          this.cellError =
            typeof detail ===
            'string'
              ? detail
              : 'Não foi possível exportar as ECOs para Excel.';
        },
      });
  }


  // =====================================================
  // PAGINAÇÃO
  // =====================================================

  previousPage(): void {

    if (
      this.page <= 1
      ||
      this.loading
    ) {

      return;
    }


    this.page--;

    this.selectedRow = null;

    this.load();
  }


  nextPage(): void {

    if (
      this.page >=
      this.pages()
      ||
      this.loading
    ) {

      return;
    }


    this.page++;

    this.selectedRow = null;

    this.load();
  }


  pages(): number {

    return Math.max(
      1,
      Math.ceil(
        this.total /
        this.pageSize
      )
    );
  }


  // =====================================================
  // EXIBIÇÃO
  // =====================================================

  displayValue(
    row: Eco,
    column: EcoColumn,
  ): string {

    const value =
      row?.[column.key];


    if (
      value === null ||
      value === undefined ||
      value === ''
    ) {

      return '-';
    }


    if (
      typeof value ===
      'boolean'
    ) {

      return value
        ? 'YES'
        : 'NO';
    }


    if (
      column.key === 'month'
      || column.key === 'release_month'
    ) {
      return monthLabel(value);
    }


    return String(
      value
    );
  }


  // =====================================================
  // HELPERS
  // =====================================================

  isBooleanColumn(
    column: EcoColumn,
  ): boolean {

    return (
      column.type ===
      FIELD_TYPES.CALC_BOOL
    );
  }


  isStatusColumn(
    column: EcoColumn,
  ): boolean {

    return (
      column.key ===
      'status'
    );
  }


  isEcoColumn(
    column: EcoColumn,
  ): boolean {

    return (
      column.key === 'eco'
      ||
      column.key === 'az_eco_no'
    );
  }


  trackColumn(
    _index: number,
    column: EcoColumn,
  ): string {

    return column.key;
  }


  trackRow(
    _index: number,
    row: Eco,
  ): string {

    return row.id;
  }


  trackGroup(
    _index: number,
    group: EcoColumnGroup,
  ): string {

    return group.key;
  }
}
