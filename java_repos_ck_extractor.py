import os
import csv
import time
import json
import shutil
import subprocess
import sys
import pandas as pd
import requests
from datetime import datetime
from git import Repo

# GitHub API configuration
TOKEN = os.getenv("GITHUB_TOKEN") or ""  
URL_REST_SEARCH = "https://api.github.com/search/repositories"
UA = "JavaReposCKExtractor"

headers_rest = {
    "Authorization": f"Bearer {TOKEN}",
    "Accept": "application/vnd.github+json",
    "User-Agent": UA,
}

def list_top_java_repos(limit=1000, per_page=100, max_retries=3):
    """
    Lista os top repositórios Java por estrelas usando a GitHub REST API.
    """
    java_repos = []
    pages = (limit + per_page - 1) // per_page
    
    print(f"[+] Buscando top {limit} repositórios Java...")
    
    for page in range(1, pages + 1):
        params = {
            "q": "language:java stars:>1",
            "sort": "stars",
            "order": "desc",
            "per_page": per_page,
            "page": page,
        }
        
        attempt = 0
        while True:
            attempt += 1
            try:
                r = requests.get(URL_REST_SEARCH, headers=headers_rest, params=params, timeout=60)

                if r.status_code == 403:
                    reset = r.headers.get("X-RateLimit-Reset")
                    wait = max(30, (int(reset) - int(time.time())) if reset else 60)
                    print(f"[REST] 403 rate-limited. Aguardando {wait}s...")
                    time.sleep(wait)
                    continue
                    
                if r.status_code >= 500 and attempt <= max_retries:
                    wait = 1.6 ** (attempt - 1)
                    print(f"[REST] {r.status_code} (página {page}). Retry em {wait:.1f}s...")
                    time.sleep(wait)
                    continue
                    
                r.raise_for_status()
                break
                
            except Exception as e:
                if attempt <= max_retries:
                    wait = 1.6 ** (attempt - 1)
                    print(f"[REST] Erro na página {page}: {e}. Retry em {wait:.1f}s...")
                    time.sleep(wait)
                    continue
                else:
                    raise e

        items = r.json().get("items", [])
        for item in items:
            java_repos.append({
                "owner": item["owner"]["login"],
                "name": item["name"],
                "full_name": item["full_name"],
                "clone_url": item["clone_url"],
                "stars": item["stargazers_count"],
                "language": item.get("language", "Java"),
                "created_at": item["created_at"],
                "updated_at": item["updated_at"]
            })
        
        print(f"[REST] Página {page}/{pages}: +{len(items)} repos Java")
        time.sleep(0.4)  # Rate limiting

    # Remove duplicates and limit to requested amount
    java_repos = list({repo["full_name"]: repo for repo in java_repos}.values())[:limit]
    return java_repos

def clone_repo(repo_url, dest_dir='temp_repo'):
    """
    Clona o repositório GitHub informado para um diretório local.
    Se o diretório já existir, ele será removido antes de clonar novamente.
    """
    if os.path.exists(dest_dir):
        shutil.rmtree(dest_dir)
    print(f"[+] Clonando repositório de {repo_url} ...")
    Repo.clone_from(repo_url, dest_dir)
    return dest_dir

def run_ck(jar_path, repo_dir, output_dir='ck_output'):
    """
    Executa o CK Tool e retorna os caminhos para os arquivos .csv gerados.
    """
    if os.path.exists(output_dir):
        shutil.rmtree(output_dir)
    os.makedirs(output_dir)

    print(f"[+] Executando CK Tool nas fontes em {repo_dir} ...")
    
    cmd = [
        'java', '-jar', jar_path,
        repo_dir,
        'true',      # usar JARs
        '0',         # max files per partition = automático
        'true',      # extrair métricas de variáveis e campos
        output_dir + os.sep
    ]

    try:
        subprocess.run(cmd, check=True)
    except subprocess.CalledProcessError as e:
        print(f"Erro ao executar o CK: {e}")
        return None

    # Caminhos para os arquivos gerados
    files = {
        'class': os.path.join(output_dir, 'class.csv'),
        'field': os.path.join(output_dir, 'field.csv'),
        'method': os.path.join(output_dir, 'method.csv'),
        'variable': os.path.join(output_dir, 'variable.csv'),
    }

    # Confirma se class.csv existe
    if not os.path.exists(files['class']):
        print("Erro: class.csv não encontrado.")
        return None

    # Confirma se outros arquivos existem (avisos)
    for file_type, file_path in files.items():
        if file_type != 'class' and not os.path.exists(file_path):
            print(f"Aviso: {file_type}.csv não encontrado. Métricas de {file_type} não estarão disponíveis.")

    return files

def process_repository(repo_info, ck_jar_path, base_output_dir='ck_results'):
    """
    Processa um único repositório: clona, executa CK, salva resultados e limpa.
    """
    owner = repo_info['owner']
    name = repo_info['name']
    full_name = repo_info['full_name']
    clone_url = repo_info['clone_url']
    
    print(f"\n[+] Processando repositório: {full_name}")
    
    # Cria diretório de saída específico para este repo
    repo_output_dir = os.path.join(base_output_dir, f"{owner}_{name}")
    os.makedirs(repo_output_dir, exist_ok=True)
    
    try:
        # Clona o repositório
        temp_repo_dir = f"temp_{owner}_{name}"
        clone_repo(clone_url, temp_repo_dir)
        
        # Executa CK
        ck_files = run_ck(ck_jar_path, temp_repo_dir, os.path.join(repo_output_dir, 'ck_output'))
        
        if ck_files:
            # Salva informações do repositório
            repo_info_file = os.path.join(repo_output_dir, 'repo_info.json')
            with open(repo_info_file, 'w', encoding='utf-8') as f:
                json.dump(repo_info, f, ensure_ascii=False, indent=2)
            
            print(f"[+] Métricas extraídas com sucesso para {full_name}")
            return True
        else:
            print(f"[!] Falha ao extrair métricas para {full_name}")
            return False
            
    except Exception as e:
        print(f"[!] Erro ao processar {full_name}: {e}")
        return False
        
    finally:
        # Limpa o diretório temporário do repositório
        if os.path.exists(temp_repo_dir):
            shutil.rmtree(temp_repo_dir)
            print(f"[+] Diretório temporário {temp_repo_dir} removido")

def save_repos_list(repos, filename='java_repos_top1000.json'):
    """
    Salva a lista de repositórios em arquivo JSON.
    """
    with open(filename, 'w', encoding='utf-8') as f:
        json.dump(repos, f, ensure_ascii=False, indent=2)
    print(f"[+] Lista de repositórios salva em {filename}")

def save_repos_csv(repos, filename='java_repos_top1000.csv'):
    """
    Salva a lista de repositórios em arquivo CSV.
    """
    fieldnames = ['owner', 'name', 'full_name', 'clone_url', 'stars', 'language', 'created_at', 'updated_at']
    
    with open(filename, 'w', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(repos)
    
    print(f"[+] Lista de repositórios salva em {filename}")

def main():
    print("== Java Repositories CK Metrics Extractor ==")
    
    # Verifica se o JAR do CK existe
    ck_jar_path = os.path.join("ck", "target", "ck-0.7.1-SNAPSHOT-jar-with-dependencies.jar")
    if not os.path.exists(ck_jar_path):
        print(f"Erro: {ck_jar_path} não encontrado.")
        print("Execute primeiro: git clone https://github.com/mauricioaniche/ck.git && cd ck && mvn clean package")
        sys.exit(1)
    
    # Lista os top 1000 repositórios Java
    try:
        java_repos = list_top_java_repos(limit=1000)
        print(f"\n[+] Encontrados {len(java_repos)} repositórios Java")
        
        # Salva a lista de repositórios
        save_repos_list(java_repos)
        save_repos_csv(java_repos)
        
        # Exibe os primeiros 10 repositórios
        print(f"\n[+] Primeiros 10 repositórios Java encontrados:")
        for i, repo in enumerate(java_repos[:10], 1):
            print(f"  {i:2d}. {repo['full_name']} ({repo['stars']} stars)")
        
        success_count = 0
        for i, repo in enumerate(java_repos[:1], 1):
            print(f'\n[{i}/{len(java_repos)}] Processando {repo["full_name"]}')
            if process_repository(repo, ck_jar_path):
                success_count += 1
            time.sleep(1)  # Rate limiting

        print(f'\n[+] Processamento concluído: {success_count}/{len(java_repos)} repositórios processados com sucesso')
        
    except Exception as e:
        print(f"Erro ao listar repositórios Java: {e}")
        sys.exit(1)

if __name__ == "__main__":
    main()