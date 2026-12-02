import io
import re
import unicodedata

from datetime import (
    date,
    datetime,
)

from types import (
    SimpleNamespace,
)

from fastapi import (
    HTTPException,
)

from openpyxl import (
    load_workbook,
)

from openpyxl.utils.datetime import (
    from_excel,
)

from sqlalchemy import (
    func,
    select,
)
from sqlalchemy.exc import IntegrityError

from app.models.entities import (
    AnalystPermission,
    Eco,
    EcoHistory,
)

from app.repository.eco_repository import (
    EcoRepository,
)

from app.repository.history_repository import (
    HistoryRepository,
)

from app.repository.settings_repository import (
    SettingsRepository,
)

from app.utils.eco_calculations import (
    MONTH_ABBR,
    compute_eco_fields,
)


class EcoImportService:

    # =========================================================
    # CONFIGURAÇÃO
    # =========================================================

    SHEET_NAME = "CTRL GERAL"

    INTERNAL_MONTHS = MONTH_ABBR

    MAX_SCAN_ROWS = 10000

    MAX_PREVIEW_ROWS = 1000

    EMPTY_ROWS_TO_STOP = 100

    MAX_EXCEL_ROW = 1_048_576

    ITEM_FORMULA_PATTERN = re.compile(
        r"^\s*=\s*\$?B\$?([0-9]+)\s*\+\s*([+-]?[0-9]+)\s*$",
        re.IGNORECASE,
    )


    # =========================================================
    # COLUNAS DA PLANILHA
    #
    # Somente campos de origem são importados.
    #
    # Fórmulas como:
    #
    # GAP
    # MONTH
    # AU
    # GROUP
    # ECO Origem
    # AZ Gap
    # Release Month
    # etc.
    #
    # NÃO são importadas.
    # =========================================================

    COLUMN_SPECS = {
        # -----------------------------------------------------
        # IDENTIFICAÇÃO
        # -----------------------------------------------------

        4: {
            "field": "product",
            "header": "PRODUCT",
            "type": "text",
        },

        6: {
            "field": "obu",
            "header": "OBU",
            "type": "text",
        },

        # -----------------------------------------------------
        # CLASSIFICAÇÃO
        # -----------------------------------------------------

        8: {
            "field": "owner",
            "header": "OWNER",
            "type": "text",
        },

        9: {
            "field": "item_type",
            "header": "ITEM TYPE",
            "type": "text",
        },

        10: {
            "field": "eco_type",
            "header": "ECO TYPE",
            "type": "text",
        },

        11: {
            "field": "change_bom",
            "header": "CHANGE BOM?",
            "type": "text",
        },

        12: {
            "field": "status",
            "header": "STATUS",
            "type": "text",
        },

        13: {
            "field": "receb",
            "header": "RECEB.",
            "type": "text",
        },

        # -----------------------------------------------------
        # ECO HQ
        # -----------------------------------------------------

        14: {
            "field": "eco",
            "header": "ECO",
            "type": "text",
        },

        15: {
            "field": "change_reason",
            "header": "CHANGE REASON",
            "type": "text",
        },

        16: {
            "field": "hq_eco_release_date",
            "header": "HQ ECO RELEASE DATE",
            "type": "date",
        },

        17: {
            "field": "az_eco_register_date",
            "header": "AZ ECO REGISTER DATE",
            "type": "date",
        },

        18: {
            "field": "auto_ecr",
            "header": "AUTO ECR?",
            "type": "text",
        },

        21: {
            "field": "council_meeting_week",
            "header": "COUNCIL MEETING WEEK",
            "type": "text",
        },

        # -----------------------------------------------------
        # ORIGEM 1
        # -----------------------------------------------------

        22: {
            "field": "hz_in_kr_eco_1",
            "header": "HZ/IN/KR ECO(1)",
            "type": "text",
        },

        23: {
            "field": "hz_sh_in_receive_date_1",
            "header": "HZ/IN/KR RECEIVE DATE (1)",
            "type": "date",
        },

        # -----------------------------------------------------
        # ORIGEM 2
        # -----------------------------------------------------

        25: {
            "field": "hz_in_kr_eco_2",
            "header": "HZ/IN/KR ECO(2)",
            "type": "text",
        },

        26: {
            "field": "hz_sh_in_receive_date_2",
            "header": "HZ/SH/IN RECEIVE DATE (2)",
            "type": "date",
        },

        # -----------------------------------------------------
        # ORIGEM 3
        # -----------------------------------------------------

        28: {
            "field": "hz_in_kr_eco_3",
            "header": "HZ/IN/KR ECO(3)",
            "type": "text",
        },

        29: {
            "field": "hz_sh_in_receive_date_3",
            "header": "HZ/SH/IN RECEIVE DATE (3)",
            "type": "date",
        },

        # -----------------------------------------------------
        # AZ ECO
        # -----------------------------------------------------

        31: {
            "field": "az_eco_no",
            "header": "AZ_ECO_NO.",
            "type": "text",
        },

        32: {
            "field": "change_reason2",
            "header": "CHANGE REASON2",
            "type": "text",
        },

        33: {
            "field": "change_bom_az",
            "header": "CHANGE BOM?",
            "type": "text",
        },

        34: {
            "field": "az_eco_creation_date",
            "header": "AZ ECO CREATION DATE",
            "type": "date",
        },

        # -----------------------------------------------------
        # AGREEMENT OTHER DEPTS
        # -----------------------------------------------------

        37: {
            "field": "effective_date",
            "header": "EFFECTIVE DATE",
            "type": "date",
        },

        39: {
            "field": "agreement_start_1",
            "header":
                "AGREEMENT OTHER DEPTS START (1)",
            "type": "date",
        },

        40: {
            "field": "agreement_finish_1",
            "header":
                "AGREEMENT OTHER DEPTS FINSHI (1)",
            "type": "date",
        },

        42: {
            "field": "agreement_start_2",
            "header":
                "AGREEMENT OTHER DEPTS START (2)",
            "type": "date",
        },

        43: {
            "field": "agreement_finish_2",
            "header":
                "AGREEMENT OTHER DEPTS FINSHI (2)",
            "type": "date",
        },

        45: {
            "field": "agreement_start_3",
            "header":
                "AGREEMENT OTHER DEPTS START (3)",
            "type": "date",
        },

        46: {
            "field": "agreement_finish_3",
            "header":
                "AGREEMENT OTHER DEPTS FINSHI (3)",
            "type": "date",
        },

                # -----------------------------------------------------
        # R&D APPROVAL
        # -----------------------------------------------------

        49: {
            "field": "second_aprov_rd",
            "header": "2ST APROV R&D",
            "type": "text",
        },

        50: {
            "field": "second_aprov_rd_start_1",
            "header":
                "2ST APROV R&D START (1)",
            "type": "date",
        },

        51: {
            "field": "second_aprov_rd_finish_1",
            "header":
                "2ST APROV R&D FINISH (1)",
            "type": "date",
        },

        53: {
            "field": "second_aprov_rd_start_2",
            "header":
                "2ST APROV R&D START (2)",
            "type": "date",
        },

        54: {
            "field": "second_aprov_rd_finish_2",
            "header":
                "2ST APROV R&D FINISH (2)",
            "type": "date",
        },
        # -----------------------------------------------------
        # ADICIONAIS
        # -----------------------------------------------------

        65: {
            "field": "change_reason_az",
            "header": "CHANGE REASON",
            "type": "text",
        },

        66: {
            "field": "model_az",
            "header": "MODEL",
            "type": "text",
        },

        67: {
            "field": "new_model",
            "header":
                "NEW MODEL? (CHECK IN NPI PLAN 26Y)",
            "type": "text",
        },

        68: {
            "field": "origem_approval",
            "header": "ORIGEM APPROVAL",
            "type": "text",
        },

        69: {
            "field": "event",
            "header": "EVENT",
            "type": "text",
        },

        70: {
            "field": "comments",
            "header": "COMMENTS",
            "type": "text",
        },

        # -----------------------------------------------------
        # SET ECO
        # -----------------------------------------------------

        71: {
            "field": "set_eco",
            "header": "SET ECO",
            "type": "text",
        },

        72: {
            "field": "set_eco_register_date",
            "header": "SET ECO REGISTER DATE",
            "type": "date",
        },

        73: {
            "field": "set_eco_release_date",
            "header": "SET ECO RELEASE DATE",
            "type": "date",
        },

        74: {
            "field": "set_eco_change_reason",
            "header": "CHANGE REASON",
            "type": "text",
        },

        75: {
            "field": "set_eco_model",
            "header": "MODEL",
            "type": "text",
        },
    }


    # =========================================================
    # CAMPOS YES / NO
    # =========================================================

    YES_NO_FIELDS = {
        "change_bom",
        "auto_ecr",
        "change_bom_az",
        "new_model",
        "event",
    }


    # =========================================================
    # OPÇÕES
    # =========================================================

    ITEM_TYPE_OPTIONS = {
        "MEC",
        "DEV",
        "ELET",
    }


    ECO_TYPE_OPTIONS = {
        "LOCAL",
        "TOOL",
        "TEMP",
        "DC-ECO",
        "SOFTWARE",
        "REGULAR",
        "DESENHO - IMPRESSOS/BOX",
        "DESENHO - NÃO APLICADA A AZ",
        "DESENHO - ENVIADA E-MAIL",
        "DESENHO",
    }


    STATUS_OPTIONS = {
        "WORKING",
        "ON HOLD",
        "WAITING HZ/IN/ND",
        "MEC/HW ANALISYS",
        "COUNCIL MEETING",
        "PROCESSING",
        "SPOC ON APPROVAL",
        "WAITING NEW ECO TO FIX BOM",
        "REJECTED",
        "RELEASED",
        "TO BE CANCELLED",
        "CANCELLED",
    }


    RECEB_OPTIONS = {
        "NORMAL",
        "MISSING 1",
        "MISSING 2",
    }


    ORIGEM_APPROVAL_OPTIONS = {
        "HQ",
        "ND",
        "RC",
        "HZ",
        "HQ/HZ",
        "IN",
        "MISSING",
        "NA",
    }


    # =========================================================
    # CONSTRUTOR
    # =========================================================

    def __init__(
        self,
        db,
        user,
    ):
        self.db = db
        self.user = user

        self.settings = (
            SettingsRepository(
                db
            )
        )

        self.ecos = (
            EcoRepository(
                db
            )
        )

        self.history = (
            HistoryRepository(
                db
            )
        )


    # =========================================================
    # PERMISSÃO
    # =========================================================

    def _can_bulk_edit(
        self,
    ):
        if (
            self.user.role
            ==
            "admin"
        ):
            return True


        permission = (
            self.db.scalar(
                select(
                    AnalystPermission
                ).where(
                    AnalystPermission.user_email
                    ==
                    self.user.email
                )
            )
        )


        return bool(
            permission
            and
            permission.can_bulk_edit
        )


    def _ensure_permission(
        self,
    ):
        if self._can_bulk_edit():
            return


        raise HTTPException(
            status_code=403,
            detail=(
                "Você não possui permissão "
                "para importar ECOs em massa."
            ),
        )


    # =========================================================
    # NORMALIZAÇÃO
    # =========================================================

    @staticmethod
    def _normalize_header(
        value,
    ):
        if value is None:
            return ""


        text = str(
            value
        )


        text = text.replace(
            "\n",
            " ",
        )


        text = text.replace(
            "\r",
            " ",
        )


        return (
            " ".join(
                text.split()
            )
            .strip()
            .upper()
        )


    @staticmethod
    def _option_key(
        value,
    ):
        if value is None:
            return ""


        text = (
            str(value)
            .strip()
            .upper()
        )


        text = (
            unicodedata
            .normalize(
                "NFKD",
                text,
            )
        )


        text = "".join(
            char
            for char
            in text
            if not unicodedata.combining(
                char
            )
        )


        text = re.sub(
            r"\s*/\s*",
            "/",
            text,
        )


        text = re.sub(
            r"\s*-\s*",
            " - ",
            text,
        )


        text = " ".join(
            text.split()
        )


        return text


    @staticmethod
    def _clean_text(
        value,
    ):
        if value is None:
            return None


        if isinstance(
            value,
            bool,
        ):
            return (
                "YES"
                if value
                else "NO"
            )


        text = str(
            value
        ).strip()


        if (
            not text
            or
            text
            in {
                "-",
                "—",
            }
        ):
            return None


        return text


    # =========================================================
    # CANONICALIZAÇÃO DAS OPÇÕES
    # =========================================================

    def _canonical_option(
        self,
        value,
        options,
    ):
        cleaned = (
            self._clean_text(
                value
            )
        )


        if cleaned is None:
            return None


        expected_key = (
            self._option_key(
                cleaned
            )
        )


        for option in options:

            if (
                self._option_key(
                    option
                )
                ==
                expected_key
            ):
                return option


        return cleaned


    def _normalize_field_value(
        self,
        field,
        value,
    ):
        cleaned = (
            self._clean_text(
                value
            )
        )


        if cleaned is None:
            return None


        # -----------------------------------------------------
        # YES / NO
        # -----------------------------------------------------

        if (
            field
            in self.YES_NO_FIELDS
        ):
            key = (
                self._option_key(
                    cleaned
                )
            )


            if key in {
                "YES",
                "SIM",
                "TRUE",
                "1",
            }:
                return "YES"


            if key in {
                "NO",
                "NAO",
                "FALSE",
                "0",
            }:
                return "NO"


            return cleaned


        # -----------------------------------------------------
        # STATUS
        # -----------------------------------------------------

        if field == "status":

            return (
                self._canonical_option(
                    cleaned,
                    self.STATUS_OPTIONS,
                )
            )


        # -----------------------------------------------------
        # ITEM TYPE
        # -----------------------------------------------------

        if field == "item_type":

            return (
                self._canonical_option(
                    cleaned,
                    self.ITEM_TYPE_OPTIONS,
                )
            )


        # -----------------------------------------------------
        # ECO TYPE
        # -----------------------------------------------------

        if field == "eco_type":

            return (
                self._canonical_option(
                    cleaned,
                    self.ECO_TYPE_OPTIONS,
                )
            )


        # -----------------------------------------------------
        # RECEB
        # -----------------------------------------------------

        if field == "receb":

            return (
                self._canonical_option(
                    cleaned,
                    self.RECEB_OPTIONS,
                )
            )


        # -----------------------------------------------------
        # ORIGEM APPROVAL
        # -----------------------------------------------------

        if (
            field
            ==
            "origem_approval"
        ):

            return (
                self._canonical_option(
                    cleaned,
                    self.ORIGEM_APPROVAL_OPTIONS,
                )
            )


        # -----------------------------------------------------
        # OBU
        # -----------------------------------------------------

        if field == "obu":

            return cleaned.upper()


        # -----------------------------------------------------
        # ECO
        # -----------------------------------------------------

        if field == "eco":

            return cleaned.upper()


        return cleaned


    # =========================================================
    # VALIDAÇÃO DE OPÇÃO
    # =========================================================

    def _validate_option(
        self,
        field,
        value,
        errors,
    ):
        if value is None:
            return


        options = None


        if field in self.YES_NO_FIELDS:

            options = {
                "YES",
                "NO",
            }


        elif field == "item_type":

            options = (
                self.ITEM_TYPE_OPTIONS
            )


        elif field == "eco_type":

            options = (
                self.ECO_TYPE_OPTIONS
            )


        elif field == "status":

            options = (
                self.STATUS_OPTIONS
            )


        elif field == "receb":

            options = (
                self.RECEB_OPTIONS
            )


        elif (
            field
            ==
            "origem_approval"
        ):

            options = (
                self.ORIGEM_APPROVAL_OPTIONS
            )


        if options is None:
            return


        if value not in options:

            errors.append(
                (
                    f"Valor inválido para "
                    f"{field}: {value}"
                )
            )


    # =========================================================
    # DATAS
    # =========================================================

    def _parse_date(
        self,
        value,
        workbook_epoch,
    ):
        if value is None:
            return None


        if isinstance(
            value,
            datetime,
        ):
            return value.date()


        if isinstance(
            value,
            date,
        ):
            return value


        if isinstance(
            value,
            (
                int,
                float,
            ),
        ):
            try:

                parsed = from_excel(
                    value,
                    epoch=(
                        workbook_epoch
                    ),
                )


                if isinstance(
                    parsed,
                    datetime,
                ):
                    return parsed.date()


                if isinstance(
                    parsed,
                    date,
                ):
                    return parsed


            except Exception:

                return None


        if isinstance(
            value,
            str,
        ):

            text = (
                value
                .strip()
            )


            if not text:
                return None


            formats = [
                "%Y-%m-%d",
                "%d/%m/%Y",
                "%d/%m/%y",
                "%m/%d/%Y",
            ]


            for date_format in formats:

                try:

                    return (
                        datetime.strptime(
                            text,
                            date_format,
                        )
                        .date()
                    )


                except ValueError:

                    continue


        return None


    # =========================================================
    # ENCONTRAR CABEÇALHO
    # =========================================================

    def _find_header_row(
        self,
        worksheet,
    ):
        """
        Aceita:

        - planilha original, onde o header está
          normalmente na linha 7;

        - XLSX exportado pelo próprio sistema,
          onde o header fica na linha 2.

        Não dependemos de um número fixo.
        """

        max_row = 30


        for row_number in range(
            1,
            max_row + 1,
        ):

            gap = (
                self._normalize_header(
                    worksheet.cell(
                        row=row_number,
                        column=1,
                    ).value
                )
            )


            item = (
                self._normalize_header(
                    worksheet.cell(
                        row=row_number,
                        column=2,
                    ).value
                )
            )


            eco = (
                self._normalize_header(
                    worksheet.cell(
                        row=row_number,
                        column=14,
                    ).value
                )
            )


            register_date = (
                self._normalize_header(
                    worksheet.cell(
                        row=row_number,
                        column=17,
                    ).value
                )
            )


            if (
                gap == "GAP"
                and
                item == "ITEM"
                and
                eco == "ECO"
                and
                register_date
                ==
                "AZ ECO REGISTER DATE"
            ):

                return row_number


        raise HTTPException(
            status_code=422,
            detail=(
                "Não foi possível localizar "
                "o cabeçalho da aba CTRL GERAL."
            ),
        )


    # =========================================================
    # VALIDAR ESTRUTURA
    # =========================================================

    def _validate_headers(
        self,
        worksheet,
        header_row,
    ):
        invalid = []


        for (
            column,
            spec,
        ) in self.COLUMN_SPECS.items():

            actual = (
                self._normalize_header(
                    worksheet.cell(
                        row=header_row,
                        column=column,
                    ).value
                )
            )


            expected = (
                self._normalize_header(
                    spec["header"]
                )
            )


            # Alguns títulos da planilha possuem
            # observações complementares.

            if (
                expected
                not in actual
                and
                actual
                not in expected
            ):

                invalid.append(
                    {
                        "column":
                            column,

                        "field":
                            spec[
                                "field"
                            ],

                        "expected":
                            spec[
                                "header"
                            ],

                        "found":
                            (
                                actual
                                or
                                "(vazio)"
                            ),
                    }
                )


        if invalid:

            details = "; ".join(
                (
                    f"coluna {item['column']} "
                    f"esperada '{item['expected']}', "
                    f"encontrada '{item['found']}'"
                )
                for item
                in invalid[:8]
            )


            raise HTTPException(
                status_code=422,
                detail=(
                    "A estrutura da aba "
                    "CTRL GERAL não corresponde "
                    "ao modelo esperado. "
                    f"{details}"
                ),
            )


    # =========================================================
    # LINHA VAZIA
    # =========================================================

    def _row_has_source_data(
        self,
        cells,
    ):
        # ITEM
        if (
            len(cells) >= 2
            and
            cells[1].value
            not in {
                None,
                "",
            }
        ):
            return True


        for column in self.COLUMN_SPECS:

            index = (
                column - 1
            )


            if (
                index
                >= len(cells)
            ):
                continue


            value = (
                cells[
                    index
                ].value
            )


            if value not in {
                None,
                "",
            }:

                return True


        return False


    # =========================================================
    # ITEM DA PLANILHA
    # =========================================================

    @staticmethod
    def _source_item(
        value,
    ):
        if value is None:
            return None


        if isinstance(
            value,
            bool,
        ):
            return None


        if isinstance(
            value,
            int,
        ):
            return value


        if isinstance(
            value,
            float,
        ):
            if value.is_integer():
                return int(
                    value
                )

            return None


        try:

            return int(
                str(value)
                .strip()
            )


        except (
            TypeError,
            ValueError,
        ):

            return None


    @classmethod
    def _resolve_source_items(
        cls,
        worksheet,
        cached_worksheet,
        start_row,
        end_row,
    ):
        """Resolve numeric ITEM cells and the supported safe formula subset."""
        source_cells = {}

        formula_rows = worksheet.iter_rows(
            min_row=start_row,
            max_row=end_row,
            min_col=2,
            max_col=2,
        )
        cached_rows = cached_worksheet.iter_rows(
            min_row=start_row,
            max_row=end_row,
            min_col=2,
            max_col=2,
        )

        for row_number, (formula_cells, cached_cells) in enumerate(
            zip(formula_rows, cached_rows),
            start=start_row,
        ):
            formula_cell = formula_cells[0]
            cached_cell = cached_cells[0]
            source_cells[row_number] = (
                formula_cell.value,
                formula_cell.data_type == "f",
                cached_cell.value,
            )

        resolved = {}

        def resolve(row_number):
            if row_number in resolved:
                return resolved[row_number]

            path = []
            visited = set()
            current_row = row_number

            while current_row not in resolved:
                if current_row in visited:
                    resolved[current_row] = (
                        None,
                        f"referência circular detectada em B{current_row}.",
                    )
                    break

                visited.add(current_row)
                cell_value, is_formula, cached_value = source_cells.get(
                    current_row,
                    (None, False, None),
                )

                if not is_formula:
                    item = cls._source_item(cell_value)
                    if item is None:
                        resolved[current_row] = (
                            None,
                            f"B{current_row} está vazia ou não contém "
                            "um número inteiro.",
                        )
                    elif item <= 0:
                        resolved[current_row] = (
                            None,
                            f"B{current_row} deve conter um inteiro positivo.",
                        )
                    else:
                        resolved[current_row] = (item, None)
                    break

                match = cls.ITEM_FORMULA_PATTERN.fullmatch(
                    str(cell_value or "")
                )
                if match is None:
                    resolved[current_row] = (
                        None,
                        f"fórmula não suportada em B{current_row}. "
                        "Use um valor inteiro ou uma fórmula no formato "
                        "=B<linha>+<inteiro>.",
                    )
                    break

                referenced_row_text, offset_text = match.groups()
                if len(referenced_row_text) > 7:
                    resolved[current_row] = (
                        None,
                        f"referência de linha fora dos limites em B{current_row}.",
                    )
                    break

                referenced_row = int(referenced_row_text)
                if (
                    referenced_row < start_row
                    or referenced_row > end_row
                    or referenced_row > cls.MAX_EXCEL_ROW
                ):
                    resolved[current_row] = (
                        None,
                        f"referência B{referenced_row} em B{current_row} "
                        "está fora do intervalo permitido "
                        f"({start_row} a {end_row}).",
                    )
                    break

                offset_digits = offset_text.lstrip("+-")
                if len(offset_digits) > 10:
                    resolved[current_row] = (
                        None,
                        f"constante inteira fora dos limites em B{current_row}.",
                    )
                    break

                path.append(
                    (
                        current_row,
                        referenced_row,
                        int(offset_text),
                        cached_value,
                    )
                )
                current_row = referenced_row

            for (
                formula_row,
                referenced_row,
                offset,
                cached_value,
            ) in reversed(path):
                referenced_item, reference_error = resolved.get(
                    referenced_row,
                    (None, "ITEM referenciado não pôde ser resolvido."),
                )

                if reference_error:
                    reason = (
                        "a cadeia contém uma referência circular."
                        if "circular" in reference_error
                        else "a célula referenciada não contém um ITEM válido."
                    )
                    resolved[formula_row] = (
                        None,
                        f"referência B{referenced_row} inválida: {reason}",
                    )
                    continue

                item = referenced_item + offset
                if item <= 0:
                    resolved[formula_row] = (
                        None,
                        f"o resultado da fórmula em B{formula_row} "
                        "deve ser um inteiro positivo.",
                    )
                    continue

                if cached_value not in (None, ""):
                    cached_item = cls._source_item(cached_value)
                    if cached_item is None or cached_item <= 0:
                        resolved[formula_row] = (
                            None,
                            f"o resultado armazenado para B{formula_row} "
                            "não é um inteiro positivo.",
                        )
                        continue
                    if cached_item != item:
                        resolved[formula_row] = (
                            None,
                            f"o resultado armazenado ({cached_item}) diverge "
                            f"do resultado da fórmula ({item}) em B{formula_row}.",
                        )
                        continue

                resolved[formula_row] = (item, None)

            return resolved[row_number]

        for row_number in source_cells:
            resolve(row_number)

        return resolved


    # =========================================================
    # PARSE DA LINHA
    # =========================================================

    def _parse_row(
        self,
        cells,
        row_number,
        workbook_epoch,
        source_item=None,
        source_item_error=None,
    ):
        data = {}

        errors = []

        warnings = []


        if source_item is None and source_item_error is None and len(cells) >= 2:
            source_item = self._source_item(cells[1].value)

        if source_item_error:
            errors.append(f"ITEM inválido: {source_item_error}")


        # -----------------------------------------------------
        # CAMPOS DE ORIGEM
        # -----------------------------------------------------

        for (
            column,
            spec,
        ) in self.COLUMN_SPECS.items():

            index = (
                column - 1
            )


            if (
                index
                >= len(cells)
            ):
                value = None

            else:
                cell = cells[
                    index
                ]

                value = (
                    cell.value
                )


                # Campo de origem não deve conter fórmula.

                if (
                    cell.data_type
                    ==
                    "f"
                ):

                    errors.append(
                        (
                            f"{spec['header']} "
                            "não pode conter fórmula."
                        )
                    )

                    value = None


            # -------------------------------------------------
            # DATA
            # -------------------------------------------------

            if (
                spec["type"]
                ==
                "date"
            ):

                if value in {
                    None,
                    "",
                    "-",
                }:

                    parsed = None

                else:

                    parsed = (
                        self._parse_date(
                            value,
                            workbook_epoch,
                        )
                    )


                    if (
                        parsed
                        is None
                    ):

                        errors.append(
                            (
                                f"Data inválida em "
                                f"{spec['header']}: "
                                f"{value}"
                            )
                        )


                data[
                    spec["field"]
                ] = parsed


            # -------------------------------------------------
            # TEXTO
            # -------------------------------------------------

            else:

                normalized = (
                    self._normalize_field_value(
                        spec[
                            "field"
                        ],
                        value,
                    )
                )


                self._validate_option(
                    spec[
                        "field"
                    ],
                    normalized,
                    errors,
                )


                data[
                    spec[
                        "field"
                    ]
                ] = normalized


        # -----------------------------------------------------
        # ECO OBRIGATÓRIA
        # -----------------------------------------------------

        eco_code = (
            data.get(
                "eco"
            )
        )


        if not eco_code:

            errors.append(
                "A coluna ECO está vazia."
            )


        # -----------------------------------------------------
        # CONSISTÊNCIA DE DATAS
        # -----------------------------------------------------

        self._validate_date_pairs(
            data,
            errors,
            warnings,
        )


        return {
            "excel_row":
                row_number,

            "source_item":
                source_item,

            "eco":
                eco_code,

            "data":
                data,

            "errors":
                errors,

            "warnings":
                warnings,
        }


    # =========================================================
    # VALIDAR DATAS
    # =========================================================

    def _validate_date_pairs(
        self,
        data,
        errors,
        warnings,
    ):
        pairs = [
            (
                "agreement_start_1",
                "agreement_finish_1",
                "Agreement 1",
            ),

            (
                "agreement_start_2",
                "agreement_finish_2",
                "Agreement 2",
            ),

            (
                "agreement_start_3",
                "agreement_finish_3",
                "Agreement 3",
            ),

            (
                "second_aprov_rd_start_1",
                "second_aprov_rd_finish_1",
                "R&D 1",
            ),

            (
                "second_aprov_rd_start_2",
                "second_aprov_rd_finish_2",
                "R&D 2",
            ),

            (
                "set_eco_register_date",
                "set_eco_release_date",
                "SET ECO",
            ),
        ]


        for (
            start_key,
            finish_key,
            label,
        ) in pairs:

            start = data.get(
                start_key
            )

            finish = data.get(
                finish_key
            )


            if (
                start
                and
                not finish
            ):

                warnings.append(
                    (
                        f"{label} possui data "
                        "de início, mas não possui "
                        "data de conclusão."
                    )
                )


            if (
                finish
                and
                not start
            ):

                warnings.append(
                    (
                        f"{label} possui data "
                        "de conclusão, mas não "
                        "possui data de início."
                    )
                )


            if (
                start
                and
                finish
                and
                finish < start
            ):

                errors.append(
                    (
                        f"{label}: data final "
                        "anterior à data inicial."
                    )
                )


        hq_release = (
            data.get(
                "hq_eco_release_date"
            )
        )


        az_register = (
            data.get(
                "az_eco_register_date"
            )
        )


        if (
            hq_release
            and
            az_register
            and
            az_register < hq_release
        ):

            warnings.append(
                (
                    "AZ ECO REGISTER DATE é "
                    "anterior a HQ ECO RELEASE DATE."
                )
            )


        az_creation = (
            data.get(
                "az_eco_creation_date"
            )
        )


        if (
            az_register
            and
            az_creation
            and
            az_creation < az_register
        ):

            warnings.append(
                (
                    "AZ ECO CREATION DATE é "
                    "anterior a AZ ECO REGISTER DATE."
                )
            )


    # =========================================================
    # SETTINGS
    # =========================================================

    def _settings_maps(
        self,
    ):
        obu_map = {
            str(
                item.obu
            )
            .strip()
            .upper():
                item.au

            for item
            in self.settings
            .all_obu_au()
        }


        owner_map = {
            str(
                item.owner
            )
            .strip()
            .casefold():
                item.group_name

            for item
            in self.settings
            .all_owner_group()
        }


        return (
            obu_map,
            owner_map,
        )


    # =========================================================
    # REGISTROS JÁ EXISTENTES
    # =========================================================

    def _existing_rows_by_eco(
        self,
        eco_codes,
    ):
        """
        Busca todas as linhas existentes com ECOs
        presentes no XLSX, agrupadas pelo código ECO.
        """
        normalized_codes = {
            str(code).strip().upper()
            for code in eco_codes
            if code
        }

        if not normalized_codes:
            return {}

        rows = (
            self.db.scalars(
                select(Eco).where(
                    func.upper(Eco.eco).in_(normalized_codes)
                )
            )
            .all()
        )

        grouped = {}
        for eco in rows:
            if not eco.eco:
                continue

            key = str(eco.eco).strip().upper()
            grouped.setdefault(key, []).append(eco)

        return grouped


    def _existing_rows_by_item(
        self,
        source_items,
    ):
        """
        Busca registros existentes pelos ITEMs da planilha.
        Retorna um dicionário:
            {item: Eco}
        Não modifica o banco.
        """
        valid_items = {
            item
            for item in source_items
            if isinstance(item, int)
            and not isinstance(item, bool)
            and item > 0
        }
        if not valid_items:
            return {}

        rows = self.db.scalars(
            select(Eco).where(
                Eco.item.in_(valid_items)
            )
        ).all()

        return {
            eco.item: eco
            for eco in rows
        }


    def _locked_existing_rows_by_item(
        self,
        source_items,
    ):
        """
        Consulta ECOs existentes pelo ITEM e solicita
        bloqueio das linhas até o fim da transação.
        """
        valid_items = [
            item
            for item in source_items
            if isinstance(item, int)
            and not isinstance(item, bool)
            and item > 0
        ]

        if not valid_items:
            return {}

        records = self.db.scalars(
            select(Eco)
            .where(Eco.item.in_(valid_items))
            .with_for_update()
        ).all()

        return {
            eco.item: eco
            for eco in records
        }


    def _validate_import_items_before_write(
        self,
        new_rows,
        update_rows,
    ):
        """
        Revalida os ITEMs antes de iniciar as gravações.

        Bloqueia os registros existentes e verifica
        se a classificação NEW/UPDATE continua válida.
        """
        all_rows = new_rows + update_rows

        items = [
            row["source_item"]
            for row in all_rows
        ]

        existing_by_item = self._locked_existing_rows_by_item(items)

        for row in new_rows:
            item = row["source_item"]

            if item in existing_by_item:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"O ITEM {item} foi cadastrado após "
                        "a pré-visualização. "
                        "A importação foi cancelada."
                    ),
                )

        for row in update_rows:
            item = row["source_item"]
            existing = existing_by_item.get(item)

            if existing is None:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"O ITEM {item} não existe mais. "
                        "A importação foi cancelada."
                    ),
                )

            current_eco = str(
                getattr(existing, "eco", "") or ""
            ).strip().upper()

            incoming_eco = str(
                row["eco"] or ""
            ).strip().upper()

            if current_eco != incoming_eco:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"O ITEM {item} pertence a outra ECO. "
                        "A importação foi cancelada."
                    ),
                )

        return existing_by_item


    def _normalize_existing_value(
        self,
        field,
        value,
    ):
        """Normalize database values as spreadsheet values are normalized."""
        spec = next(
            (
                candidate
                for candidate in self.COLUMN_SPECS.values()
                if candidate["field"] == field
            ),
            None,
        )

        if spec is None:
            return value

        if spec["type"] == "date":
            if isinstance(value, datetime):
                return value.date()
            return value

        return self._normalize_field_value(field, value)


    def _find_exact_existing(
        self,
        parsed_row,
        existing_rows,
    ):
        """Return an existing record only when every source field matches."""
        data = parsed_row["data"]

        for existing in existing_rows:
            is_same = True

            for spec in self.COLUMN_SPECS.values():
                field = spec["field"]
                spreadsheet_value = data.get(field)
                database_value = self._normalize_existing_value(
                    field,
                    getattr(existing, field, None),
                )

                if spreadsheet_value != database_value:
                    is_same = False
                    break

            if is_same:
                return existing

        return None

    def _get_import_changes(
        self,
        parsed_row,
        existing,
    ):
        """
        Retorna somente os campos preenchidos na planilha
        cujos valores diferem dos armazenados no banco.
        Não modifica o registro.
        """
        data = parsed_row["data"]
        changes = {}

        for spec in self.COLUMN_SPECS.values():
            field = spec["field"]
            spreadsheet_value = data.get(field)

            # Células vazias não apagam dados existentes.
            if spreadsheet_value is None:
                continue

            if (
                isinstance(spreadsheet_value, str)
                and not spreadsheet_value.strip()
            ):
                continue

            database_value = self._normalize_existing_value(
                field,
                getattr(existing, field, None),
            )

            if spreadsheet_value != database_value:
                changes[field] = spreadsheet_value

        return changes

    def _get_derived_import_changes(
        self,
        parsed_row,
        existing,
    ):
        """
        Identifica alterações nos campos derivados da importação.
        Não modifica o registro existente.
        """
        derived = parsed_row.get("derived") or {}

        field_mapping = {
            "au": "au",
            "group": "group_name",
            "month": "month",
        }

        changes = {}

        for source_field, target_field in field_mapping.items():
            new_value = derived.get(source_field)

            if new_value is None:
                continue

            if isinstance(new_value, str) and not new_value.strip():
                continue

            old_value = getattr(existing, target_field, None)

            if old_value != new_value:
                changes[target_field] = new_value

        return changes

    def _apply_import_changes(
        self,
        existing,
        changes,
    ):
        """
        Aplica os campos alterados ao registro existente.
        Não executa commit.
        """
        for field, value in changes.items():
            setattr(existing, field, value)

    # =========================================================
    # ADICIONAR CAMPOS DERIVADOS
    # =========================================================

    def _apply_derived_values(
        self,
        parsed_row,
        obu_map,
        owner_map,
    ):
        data = parsed_row[
            "data"
        ]


        errors = parsed_row[
            "errors"
        ]


        warnings = parsed_row[
            "warnings"
        ]


        obu = data.get(
            "obu"
        )


        owner = data.get(
            "owner"
        )


        # -----------------------------------------------------
        # AU
        # -----------------------------------------------------

        au = None


        if obu:

            au = (
                obu_map.get(
                    obu.upper()
                )
            )


            if au is None:

                errors.append(
                    (
                        f"OBU '{obu}' não possui "
                        "mapeamento OBU → AU "
                        "em Settings."
                    )
                )


        # -----------------------------------------------------
        # GROUP
        # -----------------------------------------------------

        group = None


        if owner:

            group = (
                owner_map.get(
                    owner.casefold()
                )
            )


            if group is None:

                errors.append(
                    (
                        f"Owner '{owner}' não possui "
                        "mapeamento Owner → Group "
                        "em Settings."
                    )
                )


        # -----------------------------------------------------
        # MONTH
        # -----------------------------------------------------

        register_date = (
            data.get(
                "az_eco_register_date"
            )
        )


        month = (
            self.INTERNAL_MONTHS[
                register_date.month
                - 1
            ]

            if register_date

            else None
        )


        if (
            register_date is None
        ):

            warnings.append(
                (
                    "MONTH não pôde ser calculado "
                    "porque AZ ECO REGISTER DATE "
                    "está vazia."
                )
            )


        # -----------------------------------------------------
        # CAMPOS CALCULADOS
        # -----------------------------------------------------

        calculation_row = (
            SimpleNamespace(
                **data
            )
        )


        computed = (
            compute_eco_fields(
                calculation_row
            )
        )


        parsed_row[
            "derived"
        ] = {
            "month":
                month,

            "au":
                au,

            "group":
                group,

            **computed,
        }


    # =========================================================
    # PREVIEW
    # =========================================================

    def _row_signature(
        self,
        parsed_row,
    ):
        """Build a signature from importable source fields only."""
        data = parsed_row["data"]

        return tuple(
            (
                spec["field"],
                data.get(spec["field"]),
            )
            for spec in self.COLUMN_SPECS.values()
        )


    # =========================================================
    # HISTÓRICO
    # =========================================================

    @staticmethod
    def _history_value(
        value,
    ):
        if value is None:
            return None


        if hasattr(
            value,
            "isoformat",
        ):

            return value.isoformat()


        return str(
            value
        )


    @staticmethod
    def _history_label(
        field,
    ):
        if field == "group_name":
            return "GROUP"


        return (
            field
            .replace(
                "_",
                " ",
            )
            .upper()
        )


    def _record_import_history(
        self,
        eco,
        data,
    ):
        """
        Registra no histórico todos os campos
        efetivamente preenchidos durante a importação.
        """

        fields = {
            "item":
                eco.item,

            "position":
                eco.position,

            "month":
                eco.month,

            "au":
                eco.au,

            "group_name":
                eco.group_name,
        }


        for (
            key,
            value,
        ) in data.items():

            if value is not None:

                fields[
                    key
                ] = value


        for (
            field,
            value,
        ) in fields.items():

            if value is None:
                continue


            self.history.add(
                EcoHistory(
                    eco_id=eco.id,

                    eco_code=eco.eco,

                    item=eco.item,

                    field_key=field,

                    field_label=(
                        self._history_label(
                            field
                        )
                    ),

                    old_value=None,

                    new_value=(
                        self._history_value(
                            value
                        )
                    ),

                    user_email=(
                        self.user.email
                    ),

                    user_name=(
                        self.user.full_name
                    ),

                    action="created",
                )
            )


    def _record_update_history(
        self,
        eco,
        changes,
    ):
        """
        Registra os valores anteriores e novos
        dos campos alterados durante a importação.
        Deve ser chamada antes de aplicar as alterações.
        Não executa commit.
        """
        for field, new_value in changes.items():
            old_value = getattr(eco, field, None)
            self.history.add(
                EcoHistory(
                    eco_id=eco.id,
                    eco_code=eco.eco,
                    item=eco.item,
                    field_key=field,
                    field_label=self._history_label(field),
                    old_value=self._history_value(old_value),
                    new_value=self._history_value(new_value),
                    user_email=self.user.email,
                    user_name=self.user.full_name,
                    action="updated",
                )
            )


    def preview(
        self,
        file_bytes,
        filename,
        _include_all_rows=False,
        classification="PRIORITIZED",
        page=1,
        *,
        new_base=False,
        settings_maps=None,
    ):
        """
        Analisa a planilha sem alterar o banco.

        Retorna:

        - linhas novas;
        - ECOs já existentes;
        - erros;
        - avisos;
        - valores derivados/calculados.

        Nenhum INSERT ou UPDATE ocorre aqui.
        """

        self._ensure_permission()

        allowed_classifications = {
            "PRIORITIZED",
            "ALL",
            "NEW",
            "UPDATE",
            "DUPLICATE",
            "ERROR",
            "CONFLICT",
        }
        classification = str(classification).upper()
        if classification not in allowed_classifications:
            raise HTTPException(
                status_code=422,
                detail="Classificação inválida para a prévia.",
            )
        if not isinstance(page, int) or isinstance(page, bool) or page < 1:
            raise HTTPException(
                status_code=422,
                detail="A página da prévia deve ser maior ou igual a 1.",
            )


        # -----------------------------------------------------
        # ARQUIVO
        # -----------------------------------------------------

        if not filename:

            raise HTTPException(
                status_code=422,
                detail=(
                    "Nome do arquivo não informado."
                ),
            )


        if not (
            filename
            .lower()
            .endswith(
                ".xlsx"
            )
        ):

            raise HTTPException(
                status_code=422,
                detail=(
                    "Formato inválido. "
                    "Envie um arquivo .xlsx."
                ),
            )


        if not file_bytes:

            raise HTTPException(
                status_code=422,
                detail=(
                    "O arquivo enviado está vazio."
                ),
            )


        # -----------------------------------------------------
        # ABRIR WORKBOOK
        # -----------------------------------------------------

        workbook = None
        cached_workbook = None

        try:

            workbook = (
                load_workbook(
                    filename=io.BytesIO(
                        file_bytes
                    ),
                    read_only=True,
                    data_only=False,
                )
            )

            cached_workbook = (
                load_workbook(
                    filename=io.BytesIO(
                        file_bytes
                    ),
                    read_only=True,
                    data_only=True,
                )
            )


        except Exception as exc:

            if cached_workbook is not None:
                cached_workbook.close()

            if workbook is not None:
                workbook.close()

            raise HTTPException(
                status_code=422,
                detail=(
                    "Não foi possível abrir "
                    "o arquivo XLSX. "
                    f"Detalhe: {exc}"
                ),
            )


        try:

            # -------------------------------------------------
            # ABA
            # -------------------------------------------------

            if (
                self.SHEET_NAME
                not in
                workbook.sheetnames
            ):

                raise HTTPException(
                    status_code=422,
                    detail=(
                        "A planilha precisa possuir "
                        "a aba 'CTRL GERAL'."
                    ),
                )


            worksheet = workbook[
                self.SHEET_NAME
            ]

            cached_worksheet = cached_workbook[
                self.SHEET_NAME
            ]


            # -------------------------------------------------
            # CABEÇALHO
            # -------------------------------------------------

            header_row = (
                self._find_header_row(
                    worksheet
                )
            )


            self._validate_headers(
                worksheet,
                header_row,
            )


            # -------------------------------------------------
            # SETTINGS
            # -------------------------------------------------

            (
                obu_map,
                owner_map,
            ) = (
                self._settings_maps() if settings_maps is None else settings_maps
            )


            # -------------------------------------------------
            # LER LINHAS
            # -------------------------------------------------

            parsed_rows = []


            consecutive_empty = 0


            start_row = (
                header_row + 1
            )


            worksheet_max_row = (
                worksheet.max_row
                or (
                    header_row
                    +
                    self.MAX_SCAN_ROWS
                )
            )


            end_row = min(
                worksheet_max_row,
                header_row
                +
                self.MAX_SCAN_ROWS,
            )

            source_items_by_row = self._resolve_source_items(
                worksheet,
                cached_worksheet,
                start_row,
                end_row,
            )


            for row_number, cells in enumerate(
                worksheet.iter_rows(
                    min_row=start_row,
                    max_row=end_row,
                    min_col=1,
                    max_col=max(self.COLUMN_SPECS),
                ),
                start=start_row,
            ):

                if not (
                    self._row_has_source_data(
                        cells
                    )
                ):

                    consecutive_empty += 1


                    if (
                        consecutive_empty
                        >=
                        self.EMPTY_ROWS_TO_STOP
                    ):
                        break


                    continue


                consecutive_empty = 0


                source_item, source_item_error = source_items_by_row.get(
                    row_number,
                    (None, "ITEM fora do intervalo de leitura."),
                )

                parsed = self._parse_row(
                    cells,
                    row_number,
                    workbook.epoch,
                    source_item=source_item,
                    source_item_error=source_item_error,
                )


                self._apply_derived_values(
                    parsed,
                    obu_map,
                    owner_map,
                )


                parsed_rows.append(
                    parsed
                )

            # -------------------------------------------------
            # SEM DADOS
            # -------------------------------------------------

            if not parsed_rows:

                raise HTTPException(
                    status_code=422,
                    detail=(
                        "Nenhuma linha de dados "
                        "foi encontrada na aba "
                        "CTRL GERAL."
                    ),
                )



            # -------------------------------------------------
            # REGISTROS EXISTENTES NO BANCO
            # -------------------------------------------------

            existing_by_eco = {} if new_base else (
                self._existing_rows_by_eco(
                    [
                        row.get(
                            "eco"
                        )
                        for row
                        in parsed_rows
                    ]
                )
            )

            existing_by_item = {} if new_base else (
                self._existing_rows_by_item(
                    [
                        row.get(
                            "source_item"
                        )
                        for row
                        in parsed_rows
                    ]
                )
            )


            # -------------------------------------------------
            # AÇÃO DE CADA LINHA
            # -------------------------------------------------

            seen_items = {}
            first_rows_by_item = {}
            duplicate_rows_by_item = {}

            for row in parsed_rows:
                source_item = row.get(
                    "source_item"
                )

                if (
                    not isinstance(source_item, int)
                    or isinstance(source_item, bool)
                    or source_item <= 0
                ):
                    if not any(
                        error.startswith("ITEM inválido:")
                        for error in row["errors"]
                    ):
                        row["errors"].append(
                            "ITEM ausente ou inválido na planilha."
                        )

                elif new_base and source_item > 2147483647:
                    row["errors"].append("ITEM excede o limite de 2147483647.")

                elif source_item in seen_items:
                    row["errors"].append(
                        f"ITEM {source_item} repetido na planilha. "
                        f"Primeira ocorrência na linha "
                        f"{seen_items[source_item]}."
                    )
                    duplicate_rows_by_item.setdefault(
                        source_item,
                        [],
                    ).append(row)

                else:
                    seen_items[source_item] = row["excel_row"]
                    first_rows_by_item[source_item] = row

            for source_item, duplicate_rows in duplicate_rows_by_item.items():
                duplicate_lines = [
                    str(row["excel_row"])
                    for row in duplicate_rows
                ]
                duplicate_location = (
                    f"na linha {duplicate_lines[0]}"
                    if len(duplicate_lines) == 1
                    else f"nas linhas {', '.join(duplicate_lines)}"
                )
                first_rows_by_item[source_item]["errors"].append(
                    f"ITEM {source_item} repetido na planilha. "
                    f"Também ocorre {duplicate_location}."
                )

            seen_signatures = {}

            for row in parsed_rows:

                eco_code = row.get(
                    "eco"
                )


                signature = self._row_signature(
                    row
                )


                first_excel_row = seen_signatures.get(
                    signature
                )


                matching_record = None
                duplicate_source = None


                if row[
                    "errors"
                ]:

                    action = "ERROR"

                elif first_excel_row is not None:

                    action = "DUPLICATE"
                    duplicate_source = "FILE"

                else:

                    seen_signatures[
                        signature
                    ] = row[
                        "excel_row"
                    ]


                    if eco_code:

                        matching_record = (
                            self._find_exact_existing(
                                row,
                                existing_by_eco.get(
                                    str(
                                        eco_code
                                    )
                                    .strip()
                                    .upper(),
                                    [],
                                ),
                            )
                        )


                    source_item = row.get(
                        "source_item"
                    )
                    item_record = existing_by_item.get(
                        source_item
                    )

                    if item_record is not None:
                        spreadsheet_eco = str(
                            row["data"].get("eco") or ""
                        ).strip().upper()
                        database_eco = str(
                            item_record.eco or ""
                        ).strip().upper()

                        if spreadsheet_eco != database_eco:
                            action = "CONFLICT"
                            row["errors"].append(
                                f"O ITEM {source_item} pertence "
                                f"à ECO {database_eco} no banco, "
                                f"mas a planilha informa "
                                f"{spreadsheet_eco}."
                            )

                        else:
                            matching_record = item_record
                            changes = self._get_import_changes(
                                row,
                                item_record,
                            )

                            derived_changes = self._get_derived_import_changes(
                                row,
                                item_record,
                            )

                            changes.update(derived_changes)

                            if changes:
                                action = "UPDATE"
                            else:
                                action = "DUPLICATE"
                                duplicate_source = "DATABASE"

                    elif matching_record is not None:
                        action = "CONFLICT"
                        row["errors"].append(
                            f"O ITEM {source_item} não existe "
                            "no banco, mas a ocorrência "
                            "informada já está cadastrada "
                            "com outro ITEM."
                        )

                    else:
                        action = "NEW"


                row[
                    "action"
                ] = action


                diagnostic_record = (
                    item_record
                    if action == "CONFLICT" and item_record is not None
                    else matching_record
                )
                row[
                    "existing"
                ] = (
                    {
                        "id": str(getattr(diagnostic_record, "id", "")),
                        "item": getattr(diagnostic_record, "item", None),
                        **(
                            {
                                "eco": getattr(diagnostic_record, "eco", None),
                                "obu": getattr(diagnostic_record, "obu", None),
                                "product": getattr(
                                    diagnostic_record,
                                    "product",
                                    None,
                                ),
                                "owner": getattr(diagnostic_record, "owner", None),
                                "status": getattr(
                                    diagnostic_record,
                                    "status",
                                    None,
                                ),
                            }
                            if action == "CONFLICT"
                            else {}
                        ),
                    }
                    if diagnostic_record
                    else None
                )


                row[
                    "duplicate_source"
                ] = duplicate_source
            # -------------------------------------------------
            # RESUMO
            # -------------------------------------------------

            total = len(
                parsed_rows
            )


            error_rows = sum(
                1
                for row
                in parsed_rows
                if (
                    row[
                        "action"
                    ]
                    ==
                    "ERROR"
                )
            )


            new_rows = sum(
                1
                for row
                in parsed_rows
                if (
                    row[
                        "action"
                    ]
                    ==
                    "NEW"
                )
            )


            update_rows = sum(
                1
                for row
                in parsed_rows
                if (
                    row[
                        "action"
                    ]
                    ==
                    "UPDATE"
                )
            )


            conflict_rows = sum(
                1
                for row in parsed_rows
                if row["action"] == "CONFLICT"
            )


            duplicate_rows = sum(
                1
                for row
                in parsed_rows
                if (
                    row[
                        "action"
                    ]
                    ==
                    "DUPLICATE"
                )
            )


            warning_rows = sum(
                1
                for row
                in parsed_rows
                if row[
                    "warnings"
                ]
            )


            valid_rows = (
                total
                -
                error_rows
            )


            if _include_all_rows:
                preview_rows = parsed_rows
                preview_mode = "ALL"
                preview_rows_total = total
                preview_filter = "ALL"
                preview_page = 1
            else:
                preview_page = page
                preview_filter = classification
                if classification == "PRIORITIZED":
                    rows_with_error = [
                        row
                        for row in parsed_rows
                        if row["action"] == "ERROR"
                    ]
                    rows_with_conflict = [
                        row
                        for row in parsed_rows
                        if row["action"] == "CONFLICT"
                    ]
                    if rows_with_error or rows_with_conflict:
                        # Interleave blockers so both types appear even when
                        # the first response reaches its 1000 row limit.
                        prioritized_blockers = []
                        max_blocker_count = max(
                            len(rows_with_error),
                            len(rows_with_conflict),
                        )
                        for index in range(max_blocker_count):
                            if index < len(rows_with_error):
                                prioritized_blockers.append(rows_with_error[index])
                            if index < len(rows_with_conflict):
                                prioritized_blockers.append(rows_with_conflict[index])
                        if rows_with_error and not rows_with_conflict:
                            preview_mode = "ERRORS"
                            selected_rows = rows_with_error
                        else:
                            blocker_ids = {id(row) for row in prioritized_blockers}
                            other_rows = [
                                row
                                for row in parsed_rows
                                if id(row) not in blocker_ids
                            ]
                            selected_rows = prioritized_blockers + other_rows
                            preview_mode = "PRIORITIZED"
                    else:
                        selected_rows = parsed_rows
                        preview_mode = "ALL"
                else:
                    if classification == "ALL":
                        selected_rows = parsed_rows
                        preview_mode = "ALL"
                    else:
                        selected_rows = [
                            row
                            for row in parsed_rows
                            if row["action"] == classification
                        ]
                        preview_mode = "FILTERED"

                preview_rows_total = len(selected_rows)
                start = (page - 1) * self.MAX_PREVIEW_ROWS
                preview_rows = selected_rows[
                    start:start + self.MAX_PREVIEW_ROWS
                ]

            preview_pages_total = (
                1
                if _include_all_rows
                else (
                    (preview_rows_total + self.MAX_PREVIEW_ROWS - 1)
                    // self.MAX_PREVIEW_ROWS
                )
            )


            return {
                "file_name":
                    filename,

                "sheet":
                    self.SHEET_NAME,

                "header_row":
                    header_row,

                "total_rows":
                    total,

                "valid_rows":
                    valid_rows,

                "new_rows":
                    new_rows,

                "update_rows":
                    update_rows,

                "conflict_rows":
                    conflict_rows,

                "duplicate_rows":
                    duplicate_rows,

                "error_rows":
                    error_rows,

                "warning_rows":
                    warning_rows,

                "can_import":
                    (
                        error_rows == 0
                        and
                        conflict_rows == 0
                        and
                        (
                            new_rows > 0
                            or
                            update_rows > 0
                        )
                    ),

                "preview_limit":
                    self.MAX_PREVIEW_ROWS,

                "preview_mode":
                    preview_mode,

                "preview_filter":
                    preview_filter,

                "preview_page":
                    preview_page,

                "preview_pages_total":
                    preview_pages_total,

                "preview_has_more":
                    (
                        not _include_all_rows
                        and preview_page < preview_pages_total
                    ),

                "preview_rows_total":
                    preview_rows_total,

                "preview_rows_count":
                    len(preview_rows),

                "preview_truncated":
                    len(preview_rows) < preview_rows_total,

                "ignored_calculated_columns": [
                    "GAP",
                    "MONTH",
                    "AU",
                    "GROUP",
                    "1-Delay ECO Register",
                    "ECO registration week",
                    "ECO Origem (1)",
                    "ECO Origem (2)",
                    "ECO Origem (3)",
                    "GAP Start AZ ECO",
                    "Contar Eco emitida > 1 dias",
                    "GAP AGREEMENT",
                    "GAP AGREEMENT OTHER DEPTS",
                    "GAP TOTAL AGREEMENT OTHER DEPTS",
                    "GAP 2ST APROV R&D",
                    "GAP TOTAL 2ST APROV R&D",
                    "ECO release week",
                    "AZ Gap",
                    "Contar Eco concluída > 7 dias",
                    "Contar Eco concluída > 10 dias",
                    "Total Gap",
                    "RELEASE MONTH",
                    "RELEASE YEAR",
                ],

                "rows":
                    preview_rows,
            }


        finally:

            cached_workbook.close()
            workbook.close()


    # =========================================================
    # IMPORTAÇÃO
    # =========================================================

    def import_file(
        self,
        file_bytes,
        filename,
    ):
        """
        Processa linhas classificadas como NEW ou UPDATE.

        Erros cancelam toda a importação; duplicatas são
        ignoradas e qualquer falha no banco provoca rollback.
        """
        self._ensure_permission()

        preview = self.preview(
            file_bytes,
            filename,
            _include_all_rows=True,
        )

        if (
            preview["error_rows"] > 0
            or preview.get("conflict_rows", 0) > 0
        ):
            error_count = preview["error_rows"]
            conflict_count = preview.get("conflict_rows", 0)
            error_label = "erro" if error_count == 1 else "erros"
            conflict_label = "conflito" if conflict_count == 1 else "conflitos"
            if error_count and conflict_count:
                message = (
                    "A importação foi cancelada porque existem "
                    f"{error_count} {error_label} e "
                    f"{conflict_count} {conflict_label}."
                )
            elif conflict_count:
                message = (
                    "A importação foi cancelada porque existem "
                    f"{conflict_count} {conflict_label}."
                )
            else:
                message = (
                    "A importação foi cancelada porque existem "
                    f"{error_count} {error_label}."
                )
            raise HTTPException(
                status_code=422,
                detail={
                    "message": message,
                    "error_rows": error_count,
                    "conflict_rows": conflict_count,
                },
            )
        new_rows = [
            row
            for row in preview["rows"]
            if row["action"] == "NEW"
        ]

        update_rows = [
            row
            for row in preview["rows"]
            if row["action"] == "UPDATE"
        ]

        if not new_rows and not update_rows:
            raise HTTPException(
                status_code=409,
                detail={
                    "message": (
                        "Nenhuma linha nova ou atualização foi "
                        "encontrada para importação."
                    ),
                    "duplicate_rows": preview.get(
                        "duplicate_rows",
                        0,
                    ),
                },
            )

        imported = []
        updated = []

        try:
            existing_by_item = self._validate_import_items_before_write(
                new_rows,
                update_rows,
            )

            next_position = (
                self.ecos.next_position()
                if new_rows
                else None
            )

            for row in new_rows:
                data = dict(row["data"])
                derived = row["derived"]

                data["au"] = derived.get("au")
                data["group_name"] = derived.get("group")
                data["month"] = derived.get("month")

                eco = Eco(
                    **data,
                    item=row["source_item"],
                    position=next_position,
                )

                self.db.add(eco)
                self.db.flush()

                self._record_import_history(
                    eco,
                    data,
                )

                imported.append(
                    {
                        "id": str(eco.id),
                        "item": eco.item,
                        "excel_row": row["excel_row"],
                        "eco": eco.eco,
                    }
                )

                next_position += 1

            # Atualiza os registros existentes identificados pelo ITEM.
            if update_rows:
                for row in update_rows:
                    item = row["source_item"]
                    existing = existing_by_item.get(item)

                    if existing is None:
                        raise HTTPException(
                            status_code=409,
                            detail=(
                                f"O ITEM {item} não foi encontrado "
                                "durante a atualização."
                            ),
                        )

                    current_eco = str(
                        getattr(existing, "eco", "") or ""
                    ).strip().upper()

                    incoming_eco = str(
                        row["eco"] or ""
                    ).strip().upper()

                    if current_eco != incoming_eco:
                        raise HTTPException(
                            status_code=409,
                            detail=(
                                f"O ITEM {item} pertence a outra ECO. "
                                "A importação foi cancelada."
                            ),
                        )

                    changes = self._get_import_changes(
                        row,
                        existing,
                    )

                    derived_changes = self._get_derived_import_changes(
                        row,
                        existing,
                    )

                    changes.update(derived_changes)

                    if not changes:
                        continue

                    self._record_update_history(
                        existing,
                        changes,
                    )

                    self._apply_import_changes(
                        existing,
                        changes,
                    )

                    updated.append(
                        {
                            "id": str(existing.id),
                            "item": existing.item,
                            "excel_row": row["excel_row"],
                            "eco": existing.eco,
                            "changed_fields": list(changes),
                        }
                    )

            self.db.commit()

        except HTTPException:
            self.db.rollback()
            raise

        except IntegrityError as exc:
            self.db.rollback()

            sqlstate = (
                getattr(exc.orig, "sqlstate", None)
                or getattr(exc.orig, "pgcode", None)
            )

            if sqlstate == "23505":
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "A importação foi cancelada porque um registro "
                        "já foi cadastrado por outra operação. "
                        "Atualize a pré-visualização e tente novamente."
                    ),
                ) from exc

            raise

        except Exception:
            self.db.rollback()
            raise

        return {
            "file_name": filename,
            "total_rows": preview["total_rows"],
            "imported_rows": len(imported),
            "updated_rows": len(updated),
            "duplicate_rows": preview.get("duplicate_rows", 0),
            "warning_rows": preview["warning_rows"],
            "error_rows": 0,
            "imported": imported,
            "updated": updated,
        }
