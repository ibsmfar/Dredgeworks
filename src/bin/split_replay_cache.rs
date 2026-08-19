use std::{
    env,
    fs::{self, File},
    io::{BufRead, BufReader, BufWriter, Read, Write},
    path::{Path, PathBuf},
};

use anyhow::{Context, Result, bail};
use chrono::{DateTime, Duration, Utc};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use zstd::stream::{read::Decoder, write::Encoder};

const TRANSACTIONS_MARKER: &[u8] = b"\"transactions\":[";

#[derive(Debug, Deserialize)]
struct CacheHeader {
    mint: String,
    pool: String,
    start: String,
    end: String,
    sol_prices: Vec<Value>,
}

#[derive(Serialize)]
struct ChunkHeader<'a> {
    mint: &'a str,
    pool: &'a str,
    start: String,
    end: String,
    estimated_helius_credits: u64,
    sol_prices: &'a [Value],
}

struct ChunkWriter {
    path: PathBuf,
    encoder: Encoder<'static, BufWriter<File>>,
    first_transaction: bool,
    transactions: u64,
}

fn main() -> Result<()> {
    let args = env::args().skip(1).collect::<Vec<_>>();
    if args.len() != 2 {
        bail!("usage: split_replay_cache CACHE_FILE CHUNKS");
    }
    let source = PathBuf::from(&args[0]);
    let chunk_count = args[1]
        .parse::<usize>()
        .context("CHUNKS must be an integer")?;
    if !(2..=12).contains(&chunk_count) {
        bail!("CHUNKS must be between 2 and 12");
    }

    let file =
        File::open(&source).with_context(|| format!("failed to open {}", source.display()))?;
    let decoder = Decoder::new(BufReader::new(file))?;
    let mut reader = BufReader::with_capacity(4 * 1024 * 1024, decoder);
    let prefix = read_through_marker(&mut reader)?;
    let mut header_json = prefix;
    header_json.extend_from_slice(b"]}");
    let header: CacheHeader =
        serde_json::from_slice(&header_json).context("invalid replay cache header")?;
    let start = DateTime::parse_from_rfc3339(&header.start)?.with_timezone(&Utc);
    let end = DateTime::parse_from_rfc3339(&header.end)?.with_timezone(&Utc);
    if end <= start {
        bail!("cache end must be after start");
    }

    let total_seconds = (end - start).num_seconds();
    let mut chunks = Vec::with_capacity(chunk_count);
    for index in 0..chunk_count {
        let chunk_start =
            start + Duration::seconds(total_seconds * index as i64 / chunk_count as i64);
        let chunk_end = if index + 1 == chunk_count {
            end
        } else {
            start + Duration::seconds(total_seconds * (index + 1) as i64 / chunk_count as i64)
        };
        chunks.push(open_chunk(
            source.parent().unwrap_or_else(|| Path::new(".")),
            &header,
            chunk_start,
            chunk_end,
        )?);
    }

    let mut raw = Vec::new();
    while read_next_object(&mut reader, &mut raw)? {
        let block_time = serde_json::from_slice::<Value>(&raw)?
            .get("blockTime")
            .and_then(Value::as_i64)
            .context("transaction missing blockTime")?;
        let index = (((block_time - start.timestamp()).max(0) * chunk_count as i64) / total_seconds)
            .clamp(0, chunk_count as i64 - 1) as usize;
        let chunk = &mut chunks[index];
        if !chunk.first_transaction {
            chunk.encoder.write_all(b",")?;
        }
        chunk.encoder.write_all(&raw)?;
        chunk.first_transaction = false;
        chunk.transactions += 1;
    }

    for mut chunk in chunks {
        chunk.encoder.write_all(b"]}")?;
        chunk.encoder.finish()?.flush()?;
        println!(
            "{} transactions={} path={}",
            chunk.path.file_name().unwrap_or_default().to_string_lossy(),
            chunk.transactions,
            chunk.path.display()
        );
    }
    Ok(())
}

fn open_chunk(
    directory: &Path,
    header: &CacheHeader,
    start: DateTime<Utc>,
    end: DateTime<Utc>,
) -> Result<ChunkWriter> {
    fs::create_dir_all(directory)?;
    let name = format!(
        "{}-{}-{}-{}.json.zst",
        header.mint,
        header.pool,
        start.format("%Y%m%dT%H%M%SZ"),
        end.format("%Y%m%dT%H%M%SZ")
    );
    let path = directory.join(name);
    let writer = BufWriter::new(File::create(&path)?);
    let mut encoder = Encoder::new(writer, 5)?;
    let encoded = serde_json::to_vec(&ChunkHeader {
        mint: &header.mint,
        pool: &header.pool,
        start: start.to_rfc3339(),
        end: end.to_rfc3339(),
        estimated_helius_credits: 0,
        sol_prices: &header.sol_prices,
    })?;
    encoder.write_all(&encoded[..encoded.len() - 1])?;
    encoder.write_all(b",\"transactions\":[")?;
    Ok(ChunkWriter {
        path,
        encoder,
        first_transaction: true,
        transactions: 0,
    })
}

fn read_through_marker(reader: &mut impl Read) -> Result<Vec<u8>> {
    let mut prefix = Vec::new();
    let mut byte = [0_u8; 1];
    loop {
        if reader.read(&mut byte)? == 0 {
            bail!("transactions marker not found");
        }
        prefix.push(byte[0]);
        if prefix.ends_with(TRANSACTIONS_MARKER) {
            return Ok(prefix);
        }
    }
}

fn read_next_object(reader: &mut impl BufRead, output: &mut Vec<u8>) -> Result<bool> {
    output.clear();
    let mut started = false;
    let mut depth = 0_u32;
    let mut in_string = false;
    let mut escaped = false;
    loop {
        let mut consumed = 0_usize;
        let mut completed = false;
        let mut array_ended = false;
        {
            let buffer = reader.fill_buf()?;
            if buffer.is_empty() {
                bail!("unexpected end of replay transaction array");
            }
            for &byte in buffer {
                consumed += 1;
                if !started {
                    match byte {
                        b'{' => {
                            started = true;
                            depth = 1;
                            output.push(byte);
                        }
                        b']' => {
                            array_ended = true;
                            break;
                        }
                        b',' | b' ' | b'\n' | b'\r' | b'\t' => {}
                        _ => bail!("unexpected byte before transaction object"),
                    }
                    continue;
                }
                output.push(byte);
                if in_string {
                    if escaped {
                        escaped = false;
                    } else if byte == b'\\' {
                        escaped = true;
                    } else if byte == b'\"' {
                        in_string = false;
                    }
                    continue;
                }
                match byte {
                    b'\"' => in_string = true,
                    b'{' => depth += 1,
                    b'}' => {
                        depth -= 1;
                        if depth == 0 {
                            completed = true;
                            break;
                        }
                    }
                    _ => {}
                }
            }
        }
        reader.consume(consumed);
        if array_ended {
            return Ok(false);
        }
        if completed {
            return Ok(true);
        }
    }
}
