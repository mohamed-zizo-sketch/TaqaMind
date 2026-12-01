import fs from "node:fs/promises";
import path from "node:path";
import { Workbook, SpreadsheetFile } from "@oai/artifact-tool";
const root = path.resolve(process.argv[2]);
const previewDir = process.argv[3];
const books = JSON.parse(await fs.readFile(path.join(root, "Scripts/workbook_inputs.json"), "utf8"));
const navy = "#233B50";
const font = "Helvetica Neue";
const colName = (index) => {
  let result = "";
  for (let n = index + 1; n; n = Math.floor((n - 1) / 26)) {
    result = String.fromCharCode(65 + (n - 1) % 26) + result;
  }
  return result;
};
function linesFor(text, width) {
  const capacity = Math.max(6, Math.floor(width * 1.08));
  let lines = 1, chars = 0;
  for (const word of String(text ?? "").split(/\s+/)) {
    if (chars && chars + word.length + 1 > capacity) {
      lines++;
      chars = 0;
    }
    if (word.length > capacity) {
      lines += Math.floor((word.length - 1) / capacity);
      chars = word.length % capacity;
    } else {
      chars += word.length + 1;
    }
  }
  return lines;
}
const qa = [];
for (const [filename, specs] of books) {
  const book = Workbook.create();
  for (const {name, title, headers, rows, widths, kind, types} of specs) {
    const sheet = book.worksheets.add(name);
    const last = colName(headers.length);
    sheet.showGridLines = false;
    sheet.getRange("A1").format.columnWidth = 2.83203125;
    sheet.getRange("A2").values = [["x"]];
    sheet.getRange("A2").format.font = {name:font, size:10, color:"#B9C6CD"};
    sheet.getRange("B2").values = [[title]];
    sheet.getRange("B2").format.font = {name:font, size:14, color:navy, bold:true};
    sheet.getRange(`B2:${last}2`).format.borders = {bottom:{style:"thin",color:"#9EBDCC"}};
    sheet.getRange("B3").values = [[name]];
    sheet.getRange("B3").format.font = {name:font,size:10,color:"#526677"};
    sheet.getRange("B2").format.rowHeight = 22;
    for (let i = 0; i < headers.length; i++) {
      sheet.getCell(4, i + 1).format.columnWidth = kind === "entry" ? Math.max(widths[i], Math.ceil(headers[i].length * 0.83)) : widths[i];
    }
    const end = 5 + rows.length;
    const block = sheet.getRange(`B5:${last}${end}`);
    block.values = [headers, ...rows];
    block.format.font = {name:font, size:10, color:navy};
    block.format.verticalAlignment = "center";
    block.format.wrapText = true;
    const header = sheet.getRange(`B5:${last}5`);
    header.format.fill = "#F2F2F2";
    header.format.font = {name:font,size:10,bold:true,color:navy};
    header.format.horizontalAlignment = "center";
    header.format.rowHeight = 28;
    for (let i = 0; i < rows.length; i++) {
      const row = sheet.getRange(`B${i + 6}:${last}${i + 6}`);
      const lines = Math.max(...rows[i].map((v, c) => linesFor(v, widths[c])));
      row.format.rowHeight = lines === 1 ? 14 : 14 * lines + 3;
      if (i % 2 === 1) row.format.fill = "#F5F9FB";
    }
    if (kind === "entry") {
      header.format.rowHeight = 36;
      sheet.getRange("B6").format.rowHeight = 20;
      for (let i = 0; i < headers.length; i++) {
        const letter = colName(i + 1);
        const input = sheet.getRange(letter + "6:" + letter + "35");
        input.setNumberFormat(types[i] === "decimal" ? "#,##0.############" : types[i] === "integer" ? "#,##0" : "@");
        input.format.font = { name:font, size:10, color:navy };
      }
    }
    if (rows.length > 5 || kind === "entry") {
      sheet.freezePanes.freezeRows(5);
    }
    if (name === "Six Tasks") {
      sheet.getRange("G6:I11").setNumberFormat("#,##0");
      sheet.getRange("G6:I11").format.horizontalAlignment = "right";
    }
    qa.push({filename, name, rowCount:rows.length, range:`B2:${last}2`});
  }
  book.recalculate();
  const problems = await book.inspect({
    kind:"match", searchTerm:"#REF!|#DIV/0!|#VALUE!|#NAME\\?|#N/A|#NUM!|#NULL!|#SPILL!|#CALC!",
    options:{useRegex:true,maxResults:30}
  });
  console.log(filename, problems.ndjson);
  const xlsx = await SpreadsheetFile.exportXlsx(book);
  await xlsx.save(path.join(root, filename));
  if (previewDir) {
    await fs.mkdir(previewDir, {recursive:true});
    for (const {name, headers} of specs) {
      const last = colName(Math.min(headers.length, 5));
      try {
        const png = await book.render({sheetName:name, range:`A1:${last}10`, scale:1, format:"png"});
        await fs.writeFile(path.join(previewDir, name + ".png"), new Uint8Array(await png.arrayBuffer()));
      } catch (error) {
        console.error(name, String(error));
        process.exitCode = 2;
      }
    }
  }
}
await fs.writeFile(path.join(previewDir || root, "xlsx_layout.json"), JSON.stringify(qa));
